"""What every script of the plugin runs on: the data dir (--data=<dir>), the user's keys, errors as messages with exit
codes, writing files safely. Imported by each script with a command line. Stdlib only.
"""
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def _data_dir():
    """--data=<dir> anywhere in argv (SKILL.md passes ${CLAUDE_PLUGIN_DATA}: Bash commands never get it as a
    variable), else $CLAUDE_PLUGIN_DATA, else the plugin's standard data dir, the same path Claude Code
    gives the plugin (scripts run by hand, tests). Taken out of argv and put
    into the environment, so scripts imported later and child processes use the same dir."""
    for i, arg in enumerate(sys.argv[1:], 1):
        if arg.startswith("--data="):
            del sys.argv[i]
            if arg[7:]:  # empty: ${CLAUDE_PLUGIN_DATA} was not substituted
                # absolute: child processes may run in another folder
                os.environ["CLAUDE_PLUGIN_DATA"] = os.path.abspath(os.path.expanduser(arg[7:]))
            break
    if os.environ.get("CLAUDE_PLUGIN_DATA"):
        return Path(os.environ["CLAUDE_PLUGIN_DATA"])
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return config / "plugins" / "data" / "foragents-0x12net"  # <plugin>-<marketplace>: plugin.json, marketplace.json


DATA = _data_dir()
UA = "Mozilla/5.0 (X11; Linux x86_64) foragents"
SECRETS = DATA / "secrets.env"  # KEY=VALUE, written by the user, never printed


def die(msg, code=2):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(code)


def run(main):
    """Entry point of a script: an expected failure (file, network, external tool, bad input) ends as a message
    and exit 2, not as a traceback. FORAGENTS_DEBUG=1 shows the traceback."""
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
    except BrokenPipeError:  # `script | head`
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(1)
    except (OSError, ValueError, re.error, http.client.HTTPException, subprocess.CalledProcessError) as e:
        if os.environ.get("FORAGENTS_DEBUG"):
            raise
        what = "bad regular expression: " if isinstance(e, re.error) else "" if isinstance(e, OSError) \
            else f"{type(e).__name__}: "
        die(f"{what}{e}")


def write_atomic(path, data):
    """Write text or bytes so that an interrupted run leaves the old file whole: a temporary file next to it, then
    a rename. A link keeps pointing at its file, the file keeps its permissions."""
    path = Path(path).resolve()
    if isinstance(data, str):
        data = data.encode("utf-8")
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        if path.exists():
            shutil.copymode(path, tmp)
        else:
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(tmp, 0o666 & ~umask)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def read_json(path):
    """A JSON object from a cache file; None if it is missing or damaged (an interrupted run): ask again."""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def secret(name):
    """A value from the environment, else from <data>/secrets.env. Values are never printed."""
    if os.environ.get(name):
        return os.environ[name].strip()
    try:
        text = SECRETS.read_text(encoding="utf-8")
    except OSError:
        return ""
    if os.name == "posix" and SECRETS.stat().st_mode & 0o077 and not secret.warned:
        secret.warned = True
        print(f"WARNING: {SECRETS} is readable by others: chmod 600 it", file=sys.stderr)
    for line in text.splitlines():
        k, eq, v = line.strip().removeprefix("export ").partition("=")
        if eq and k.strip() == name:
            return v.strip().strip("'\"")
    return ""


secret.warned = False
