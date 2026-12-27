"""Quasi-static 2D boundary-element solver for the impedance of PCB traces. Stdlib only. Units: mil, ohm.

Equivalent charges on conductors and dielectric interfaces, the lower plane by images; trapezoidal traces, solder
mask that follows the trace, coplanar ground, any number of dielectric layers, an upper plane for striplines.
Checked against the JLCPCB calculator (Polar Si9000): tests/fixtures/jlc_impedance/points.json, tests/test_fabsetup.py.
"""
import math
C1,C2,ERM,ETCH,T_OUT=1.2,0.6,3.8,0.7,1.6
def split(a,b,n,both=True):
    # cosine grading to both ends, or to the start only
    ts=[(1-math.cos(math.pi*i/n))/2 for i in range(n+1)] if both else [1-math.cos(math.pi/2*i/n) for i in range(n+1)]
    P=[(a[0]+(b[0]-a[0])*t,a[1]+(b[1]-a[1])*t) for t in ts]
    return list(zip(P,P[1:]))
def integ(p,a,b):
    """integrals over segment ab of -ln r and of -grad(-ln r)=r/r^2 at p"""
    dx,dy=b[0]-a[0],b[1]-a[1]; L=math.hypot(dx,dy); ux,uy=dx/L,dy/L
    u=(p[0]-a[0])*ux+(p[1]-a[1])*uy; v=-(p[0]-a[0])*uy+(p[1]-a[1])*ux
    if abs(v)<1e-9*L: v=0.
    r1=u*u+v*v; r2=(L-u)**2+v*v
    th=math.atan2(L-u,abs(v))+math.atan2(u,abs(v)) if v else 0.
    l1=.5*math.log(r1) if r1 else 0.; l2=.5*math.log(r2) if r2 else 0.
    pot=-(u*l1+(L-u)*l2-L+abs(v)*th)
    eu=l1-l2; ev=math.copysign(th,v) if v else 0.
    return pot,eu*ux-ev*uy,eu*uy+ev*ux
def solve(A,B):
    n=len(A)
    for i in range(n): A[i]=A[i]+[b[i] for b in B]
    m=n+len(B)
    for k in range(n):
        p=max(range(k,n),key=lambda i:abs(A[i][k])); A[k],A[p]=A[p],A[k]; rk=A[k]; ik=1/rk[k]; tail=rk[k+1:]
        for i in range(k+1,n):
            r=A[i]; f=r[k]*ik
            if f: r[k+1:]=[x-f*y for x,y in zip(r[k+1:],tail)]
    X=[]
    for c in range(n,m):
        x=[0.]*n
        for i in range(n-1,-1,-1):
            r=A[i]; x[i]=(r[c]-sum(map(lambda p,q:p*q,r[i+1:n],x[i+1:])))/r[i]
        X.append(x)
    return X
def z(w,h,er,s=None,d=None,t=T_OUT,mask=True,q=1.,side=C2,h2=None,er2=1.,below=(),above=()):
    """below: [(thickness, er)...] from the plane up to the trace, instead of h/er; above: same from the trace level up to the top plane
    w base width, s pair spacing, d gap to coplanar ground; returns Z0 or Zdiff"""
    if below: h=sum(x[0] for x in below); er=below[-1][1]
    if above: h2=sum(x[0] for x in above); er2=above[0][1]; mask=False
    n=lambda k:max(3,round(k*q)); e=ETCH/2; m=ERM if mask else (er2 if h2 else 1.)
    c=0 if s is None else (s+w)/2; sg=1 if s is None else -1
    H=h; K=H+t; xl,xr=c-w/2,c+w/2
    con=[];die=[]   # con: (seg,V,eps) ; die: (seg,eps_left,eps_right)
    def C(a,b,k,V,ep,both=True): con.extend((g,V,ep) for g in split(a,b,n(k),both))
    def D(a,b,k,el,erg,both=True):
        if el!=erg: die.extend((g,el,erg) for g in split(a,b,n(k),both))
    def F(put,a,b,k,*v):  # long run away from the trace; stripline: extra elements at the scale of the nearer plane
        x=a[0]+6*min(h,h2) if h2 else b[0]
        if x<b[0]/2: put(a,(x,a[1]),k*2//3,*v,False); put((x,a[1]),b,k*2//3,*v,False)
        else: put(a,b,k,*v,False)
    if s is None:
        C((xr,H),(0,H),10,1,er,False); C((xr-e,K),(0,K),8,1,m,False)
    else:
        C((xl,H),(xr,H),16,1,er); C((xl+e,K),(xr-e,K),12,1,m); C((xl,H),(xl+e,K),6,1,m)
        D((xl,H),(0,H),8,m,er,False)
    C((xr,H),(xr-e,K),6,1,m)
    far=max(12*h,12*w,60)
    if d is not None:
        g=xr+d; far=g+min(max(10*h,60),400)
        D((xr,H),(g,H),10,m,er)
        F(C,(g,H),(far,H),16,0,er); F(C,(g+e,K),(far,K),14,0,m); C((g,H),(g+e,K),6,0,m)
    else: F(D,(xr,H),(far,H),22,m,er)
    if mask:
        y1,y2=H+C1,K+C2
        def M(p,k,both=True): 
            D(p[0],p[1],k,1.,m,both)
        if s is None: M(((xr-e,y2),(0,y2)),8,False)
        else:
            M(((xl+e,y2),(xr-e,y2)),10)
            if s>2*side+.2: M(((xl-side,y1),(xl+e,y2)),5); M(((xl-side,y1),(0,y1)),6,False)
        if d is None: M(((xr-e,y2),(xr+side,y1)),5); M(((xr+side,y1),(far,y1)),20,False)
        else:
            M(((xr-e,y2),(xr+side,y1)),5); M(((xr+side,y1),(g-side,y1)),8); M(((g-side,y1),(g+e,y2)),5); M(((g+e,y2),(far,y2)),14,False)
    def I(y,lo,up):  # buried dielectric interface: fine under the trace, coarse beyond
        x=c+w/2+2*h; D((0,y),(x,y),22,up,lo); D((x,y),(far,y),10,up,lo,False)
    y=0
    for (a,ea),(_,eb) in zip(below,below[1:]): y+=a; I(y,ea,eb)
    y=h
    for (a,ea),(_,eb) in zip(above,above[1:]): y+=a; I(y,ea,eb)
    if h2:
        x=c+w/2+4*min(h,h2)
        if x<far/2: C((0,h+h2),(x,h+h2),24,0,m); C((x,h+h2),(far,h+h2),16,0,m,False)
        else: C((0,h+h2),(far,h+h2),30,0,m,False)
    # one matrix for both cases: without dielectrics only its conductor block is left
    el=[(g,ep,None) for g,_,ep in con]+[(g,None,(a,b)) for g,a,b in die]
    images=((1,1,1),(-1,1,sg),(1,-1,-1),(-1,-1,-sg)); pi2=2*math.pi; A=[]
    pan=[[((f[0][0]*mx,f[0][1]*my),(f[1][0]*mx,f[1][1]*my),sq) for mx,my,sq in images] for f,*_ in el]
    for g,_,dd in el:
        p=((g[0][0]+g[1][0])/2,(g[0][1]+g[1][1])/2); row=[]
        if dd:
            L=math.dist(*g); nx,ny=-(g[1][1]-g[0][1])/L,(g[1][0]-g[0][0])/L
            # medium on +n side: upper one ('a') when ny>0
            if ny<0 or (ny==0 and nx<0): nx,ny=-nx,-ny
            a,b=dd
        for im in pan:
            P=X=Y=0.
            for f0,f1,sq in im:
                u,v,o=integ(p,f0,f1); P+=sq*u;X+=sq*v;Y+=sq*o
            row.append((a-b)*(X*nx+Y*ny)/pi2 if dd else P/pi2)
        if dd: row[len(A)]+=(a+b)/2
        A.append(row)
    N=len(con); V=[float(v) for _,v,_ in con]
    def cap(M,air):
        x=solve(M,[V+[0.]*(len(M)-N)])[0]
        return sum(x[i]*math.dist(*g)*(1. if air else ep) for i,(g,v,ep) in enumerate(con) if v==1)*(2 if s is None else 1)
    ca,cd=cap([r[:N] for r in A[:N]],True),cap(A,False)
    return 376.7303/math.sqrt(ca*cd)*(1 if s is None else 2)
