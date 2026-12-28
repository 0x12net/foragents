"""What the requirements of a layout file do not mention. A reminder, no rule."""

import re

SUPPLY = re.compile(
    r"^\+|^\d+V\d*|^V(?:CC|DD|BUS|BAT|IN|OUT|SYS|EE|IO|REF|AA|S)|VCC|VDD|BAT\+|PWR",
    re.IGNORECASE,
)
RETURN = re.compile(r"(?:^|_)(?:[ADP]?GND|VSS|GROUND|EARTH)", re.IGNORECASE)
OUTSIDE = re.compile(r"(?:J|P|CN|CON|X|H|MH|TP|FID|JP|SW|S|BT|BAT)\d", re.IGNORECASE)
SMALL_NET = 8


def last(net):
    return net.rsplit("/", 1)[-1]


class Needs:
    def __init__(self, parts, nets, steps):
        self.parts, self.nets = parts, nets
        self.pins = {
            ref: {p["num"]: p for p in part["shapes"]["front"]["pads"] if p["net"]} for ref, part in parts.items()
        }
        self.named, self.followed, self.bypasses = set(), set(), set()
        for step in steps:
            if step.verb in ("want", "path", "loop"):
                keys = step.args[:2] if step.verb == "want" else step.args[0]
                for key in keys:
                    ref, _, pin = key.partition(".")
                    if pad := self.pins.get(ref, {}).get(pin.rstrip("*")):
                        self.named.add((ref, pad["net"]))
                        if step.verb != "want":
                            self.followed.add(pad["net"])
                if step.verb == "want":
                    ends = [key.partition(".")[::2] for key in keys]
                    for (ref, pin), (other, _) in (ends, ends[::-1]):
                        if ref.startswith("C") and pin in self.pins.get(ref, {}) and other in self.pins:
                            self.bypasses.add((ref, pin, other))
            elif step.verb == "pair":
                self.followed.update(step.args)
                self.named |= {(r, n) for n in step.args for r, _ in nets.get(n, ())}

    def two_pads(self, ref):
        return len(self.pins[ref]) == 2

    def device(self, ref):
        """A part with a function of its own, in contrast to connectors."""
        count = len({p["net"] for p in self.pins[ref].values()})
        return count > 2 and not OUTSIDE.match(ref)

    def supply(self, pad):
        name = last(pad["net"])
        if RETURN.search(name):
            return False
        return pad.get("type") == "power_in" or bool(SUPPLY.search(name))

    def supply_pins(self):
        """Supply pins of devices that no line mentions, with their capacitors."""
        rows = []
        for ref in self.parts:
            if not self.device(ref):
                continue
            seen = {net for other, net in self.named if other == ref}
            for number, pad in self.pins[ref].items():
                net = pad["net"]
                if net in seen or not self.supply(pad):
                    continue
                seen.add(net)
                near = sorted({r for r, _ in self.nets[net] if self.bypass(r, net)})
                rows.append([f"{ref}.{number}", net, near[:6]])
        return rows

    def bypass(self, ref, net):
        """A capacitor from a net to a ground."""
        others = {p["net"] for p in self.pins[ref].values()} - {net}
        return ref.startswith("C") and self.two_pads(ref) and any(RETURN.search(last(n)) for n in others)

    def silent_parts(self):
        """Parts that no line mentions, with the device pin each one serves."""
        spoken = {ref for ref, _ in self.named}
        rows, rest = {}, []
        for ref, pins in self.pins.items():
            if ref in spoken or OUTSIDE.match(ref) or not pins:
                continue
            serves = [
                (len(self.nets[p["net"]]), p["net"], f"{other}.{number}")
                for p in pins.values()
                if len(self.nets[p["net"]]) <= SMALL_NET
                for other, number in self.nets[p["net"]]
                if other != ref and self.device(other)
            ]
            if self.two_pads(ref) and serves:
                _, net, pin = min(serves)
                rows.setdefault((pin, net), []).append(ref)
            else:
                rest.append(ref)
        return [[*key, refs] for key, refs in rows.items()], rest

    def second_pads(self):
        """Bypass capacitors of a device with a line for one pad only."""
        rows = []
        for ref, number, device in sorted(self.bypasses):
            pins = self.pins[ref]
            if not self.two_pads(ref) or not self.device(device):
                continue
            (other,) = (n for n in pins if n != number)
            net = pins[other]["net"]
            if RETURN.search(last(net)) and (ref, net) not in self.named:
                rows.append([f"{ref}.{other}", net, device])
        return rows

    def currents(self):
        """Supplies from a connector and nets of inductors without a path or loop."""
        rows = []
        for net, pads in sorted(self.nets.items()):
            refs = {r for r, _ in pads}
            if net in self.followed or RETURN.search(last(net)):
                continue
            inductor = any(re.match(r"L\d", r) and self.two_pads(r) for r in refs)
            enters = any(OUTSIDE.match(r) for r in refs) and SUPPLY.search(last(net))
            if (inductor or enters) and len(refs) > 1:
                rows.append([net, sorted(refs)[:6]])
        return rows


def undeclared(parts, nets, steps):
    """Gaps in the declared needs, empty while a file declares none."""
    if not any(s.verb in ("want", "path", "loop", "pair") for s in steps):
        return {}
    needs = Needs(parts, nets, steps)
    serving, rest = needs.silent_parts()
    rows = {
        "supply_pins": needs.supply_pins(),
        "currents": needs.currents(),
        "second_pads": needs.second_pads(),
        "parts_at_pins": serving,
        "other_parts": rest,
    }
    return {name: found for name, found in rows.items() if found}


TITLES = {
    "supply_pins": "supply pins",
    "currents": "nets without path or loop",
    "second_pads": "ground pads of bypass capacitors",
    "parts_at_pins": "parts at device pins",
    "other_parts": "other parts",
}


def told(found):
    """One line for each kind of gap."""
    lines = []
    for name, title in TITLES.items():
        words = [
            row if isinstance(row, str) else " ".join(v if isinstance(v, str) else f"({' '.join(v)})" for v in row)
            for row in found.get(name, ())
        ]
        if words:
            between = " " if name == "other_parts" else ", "
            lines.append(f"not mentioned, {title}: {between.join(words)}")
    return lines
