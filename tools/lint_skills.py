#!/usr/bin/env python3
"""Check skills against the mechanical rules of AGENTS.md.

  python3 tools/lint_skills.py                  # every skill; exit 1 on findings
  python3 tools/lint_skills.py skills/kicad-cli # some skills (a skill dir or any file in it)
  python3 tools/lint_skills.py --hook           # Claude Code PostToolUse hook: JSON on stdin,
                                                # lints the edited skill, exit 2 sends findings back

Stdlib only. Findings are `path:line: message`.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"

FIELDS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
SECTIONS = ["Terms", "Rules", "Tools", "Workflow", "Report"]  # canonical order
RULE_GROUPS = ["Actions", "Result"]
NAME_MAX, DESC_MAX, LINES_MAX, SCENARIOS_MIN = 64, 1024, 500, 3
NUMBERED_REF = re.compile(r"\b(?:rule|requirement)s? \d", re.I)
LINK = re.compile(r"\]\(([^)\s]+)\)")
FENCE = re.compile(r"^\s*(```|~~~)")
SCRIPT_CMD = re.compile(r"""python3 ["']?\$\{CLAUDE_SKILL_DIR\}/scripts/[\w/-]+\.py["']?(?P<rest>.*)""")
FULL_FORM = ('Commands below are short: `x.py …` stands for `python3 ${CLAUDE_SKILL_DIR}/scripts/x.py '
             '--data="${CLAUDE_PLUGIN_DATA}" …`.')
SHARED_DIR = "${CLAUDE_PLUGIN_ROOT}/shared/"
ELSEWHERE = re.compile(r"^In `(\$\{CLAUDE_PLUGIN_ROOT\}/[\w/-]+/)` instead of this skill's `scripts/`: (.+)\.$", re.M)
DATA_ARG = '--data="${CLAUDE_PLUGIN_DATA}"'  # Bash commands never get CLAUDE_PLUGIN_DATA (AGENTS.md, Security)


def slug(heading):
    """GitHub anchor of a heading."""
    s = re.sub(r"[`*_]", "", heading.strip().lower())
    s = re.sub(r"[^\w\- ]", "", s)
    return s.replace(" ", "-")


def prose(lines):
    """(line number, text) outside fenced code blocks."""
    inside = False
    for i, line in enumerate(lines, 1):
        if FENCE.match(line):
            inside = not inside
            continue
        if not inside:
            yield i, line


def headings(lines, level):
    mark = "#" * level + " "
    return [(i, t[len(mark):].strip()) for i, t in prose(lines) if t.startswith(mark)]


def anchors(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    return {slug(t.lstrip("#")) for _, t in prose(lines) if t.startswith("#")}


def frontmatter(lines):
    """dict of top-level keys, index of the closing ---; None if missing."""
    if not lines or lines[0].strip() != "---":
        return None, 0
    fm, key = {}, None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return fm, i
        m = re.match(r"^([A-Za-z][\w-]*):\s*(.*)$", lines[i])
        if m:
            key = m.group(1)
            fm[key] = re.sub(r"^[>|][+-]?$", "", m.group(2).strip())
        elif key and lines[i][:1] in (" ", "\t"):  # the value goes on: a block or a folded line
            fm[key] = f"{fm[key]} {lines[i].strip()}".strip()
    return None, 0


def check_links(path, lines, out, skill_dir):
    """Relative links resolve, anchors exist; a reference does not link another reference."""
    in_refs = path.parent.name == "references"
    for i, line in prose(lines):
        for target in LINK.findall(line):
            if re.match(r"^[a-z]+:", target):
                continue  # http:, https:, mailto:
            file_part, _, anchor = target.partition("#")
            dest = (path.parent / file_part).resolve() if file_part else path
            rel = f"{path.relative_to(ROOT)}:{i}"
            if not dest.exists():
                out.append(f"{rel}: link to a missing file: {target}")
                continue
            if anchor and dest.suffix == ".md" and anchor not in anchors(dest):
                out.append(f"{rel}: link to a missing heading: {target}")
            if in_refs and dest.parent == path.parent and dest != path:
                out.append(f"{rel}: a reference links another reference ({target}); link it from SKILL.md")
            try:
                dest.relative_to(skill_dir)
            except ValueError:
                if dest.is_relative_to(SKILLS):
                    out.append(f"{rel}: link into another skill ({target}); name the skill instead")


def check_numbered_refs(path, lines, out):
    for i, line in prose(lines):
        if NUMBERED_REF.search(line):
            out.append(f"{path.relative_to(ROOT)}:{i}: refers to a rule by number; refer by its name")


def check_sections(path, lines, out):
    rel = path.relative_to(ROOT)
    h2 = headings(lines, 2)
    names = [t for _, t in h2]
    known = [n for n in names if n in SECTIONS]
    if known != sorted(known, key=SECTIONS.index):
        out.append(f"{rel}: sections out of order: {', '.join(known)}; expected order {', '.join(SECTIONS)}")
    for n in set(known):
        if names.count(n) > 1:
            out.append(f"{rel}: section '{n}' appears twice")
    if "Workflow" in names:  # task-section skills (no Workflow) may have their own sections
        for i, t in h2:
            if t not in SECTIONS:
                out.append(f"{rel}:{i}: section '{t}' is not in the template ({', '.join(SECTIONS)}); "
                           "move it to references/ or into a section")
    # ### groups inside Rules: only Actions, Result, in that order
    starts = [i for i, _ in h2] + [len(lines) + 1]
    for k, (i, t) in enumerate(h2):
        if t != "Rules":
            continue
        groups = [(j, g) for j, g in headings(lines, 3) if i < j < starts[k + 1]]
        got = [g for _, g in groups]
        for j, g in groups:
            if g not in RULE_GROUPS:
                out.append(f"{rel}:{j}: Rules group '{g}' must be one of {', '.join(RULE_GROUPS)}")
        valid = [g for g in got if g in RULE_GROUPS]
        if valid != sorted(valid, key=RULE_GROUPS.index):
            out.append(f"{rel}:{i}: Rules groups out of order; expected Actions, then Result")


def check_data_arg(path, lines, out):
    """Every script command passes the plugin data dir right after the script path."""
    rel = path.relative_to(ROOT)
    for i, line in enumerate(lines, 1):
        for m in SCRIPT_CMD.finditer(line):
            if not m.group("rest").startswith(" " + DATA_ARG):
                out.append(f"{rel}:{i}: script command without {DATA_ARG} right after the script")


def check_short_form(path, lines, out):
    """A skill with script commands gives their full form once, in Tools; the rest is `script.py …`."""
    rel, text = path.relative_to(ROOT), "\n".join(lines)
    full = len(SCRIPT_CMD.findall(text))
    if re.search(r"^[ \t]*[\w-]+\.py ", text, re.M) and FULL_FORM not in text:
        out.append(f"{rel}: commands without their full form; add to Tools: {FULL_FORM}")
    if full > 1:
        out.append(f"{rel}: {full} commands with the full path; write `script.py …`, the full form stands in Tools once")


def check_script_places(path, text, allowed, out):
    """Scripts outside the skill's folder: Tools says where each one is, and allowed-tools covers that folder."""
    rel, named = path.relative_to(ROOT), {}
    for folder, names in ELSEWHERE.findall(text):
        for n in re.findall(r"`([\w-]+\.py)`", names):
            named[n] = folder
            if not (ROOT / folder.replace("${CLAUDE_PLUGIN_ROOT}/", "") / n).exists():
                out.append(f"{rel}: {n} is not in {folder}")
        if f"Bash(python3 {folder}*)" not in allowed:
            out.append(f"{rel}: allowed-tools lacks Bash(python3 {folder}*)")
    own = {s.name for s in (path.parent / "scripts").glob("*.py")}
    used = set(re.findall(r"^[ \t]*([\w-]+\.py) ", text, re.M))
    used |= {s.name for s in (ROOT / "shared").glob("*.py") if re.search(rf"`{re.escape(s.name)}[ `]", text)}
    for n in sorted(used - own - set(named)):
        out.append(f"{rel}: {n} is not in the skill's scripts/; add to Tools: In `{SHARED_DIR}` instead of "
                   f"this skill's `scripts/`: `{n}`.")


def check_scripts_take_data(folder, out):
    for s in sorted(folder.rglob("*.py")):
        text = s.read_text(encoding="utf-8")
        if '__name__ == "__main__"' in text and "--data=" not in text \
                and not re.search(r"^\s*(import|from) (script_runtime|klt|kicad|fabsetup)\b", text, re.M):
            out.append(f"{s.relative_to(ROOT)}: does not take --data=<dir> (AGENTS.md, Security: import script_runtime)")


def check_ref_to_ref(path, text, names, out):
    """AGENTS.md, references/: the agent may read a file reached from another reference only partly."""
    for n in sorted(names - {path.name}):
        if re.search(r"(?<![\w-])" + re.escape(n), text):
            out.append(f"{path.relative_to(ROOT)}: sends the agent to {n}; route it through a step of SKILL.md")


def check_scenarios(skill_dir, out):
    f = ROOT / "tests" / "scenarios" / f"{skill_dir.name}.md"
    rel = f.relative_to(ROOT)
    if not f.exists():
        out.append(f"{rel}: missing; AGENTS.md, Checking changes: at least {SCENARIOS_MIN} scenarios per skill")
        return
    text = f.read_text(encoding="utf-8")
    n = len(re.findall(r"^\d+\. ", text, re.M))
    if n < SCENARIOS_MIN:
        out.append(f"{rel}: {n} scenarios, at least {SCENARIOS_MIN}")
    for start in ("Loads:", "Stays off:"):
        if not re.search("^" + start, text, re.M):
            out.append(f"{rel}: no '{start}' line with trigger prompts")


def lint_skill(skill_dir):
    out = []
    skill = skill_dir / "SKILL.md"
    if not skill.exists():
        return [f"{skill_dir.relative_to(ROOT)}: no SKILL.md"]
    rel = skill.relative_to(ROOT)
    text = skill.read_text(encoding="utf-8")
    lines = text.splitlines()

    fm, end = frontmatter(lines)
    if fm is None:
        out.append(f"{rel}:1: no frontmatter (--- … ---)")
        fm = {}
    for key in fm:
        if key not in FIELDS:
            out.append(f"{rel}: frontmatter field '{key}' is not an Agent Skills field")
    name, desc = fm.get("name", ""), fm.get("description", "")
    if name != skill_dir.name:
        out.append(f"{rel}: name '{name}' differs from the folder name '{skill_dir.name}'")
    if not re.fullmatch(r"[a-z0-9-]{1,%d}" % NAME_MAX, name or "?"):
        out.append(f"{rel}: name must be 1-{NAME_MAX} of lowercase letters, digits, '-'")
    if re.search(r"claude|anthropic", name):
        out.append(f"{rel}: name must not contain 'claude' or 'anthropic'")
    if not desc:
        out.append(f"{rel}: no description")
    elif len(desc) > DESC_MAX:
        out.append(f"{rel}: description is {len(desc)} characters, limit {DESC_MAX}")
    elif not re.search(r"\bUse (when|to|for)\b", desc):
        out.append(f"{rel}: description does not say when to use the skill ('Use when …')")

    if len(lines) > LINES_MAX:
        out.append(f"{rel}: {len(lines)} lines, limit {LINES_MAX}")
    if not any(t.startswith("# ") for _, t in prose(lines[end + 1:])):
        out.append(f"{rel}: no '# Title' heading")

    check_sections(skill, lines, out)
    check_numbered_refs(skill, lines, out)
    check_links(skill, lines, out, skill_dir)
    check_data_arg(skill, lines, out)
    check_short_form(skill, lines, out)
    check_script_places(skill, text, fm.get("allowed-tools", ""), out)
    check_scripts_take_data(skill_dir / "scripts", out)

    refs = skill_dir / "references"
    if refs.is_dir():
        linked = {(skill.parent / t.partition("#")[0]).resolve()
                  for _, line in prose(lines) for t in LINK.findall(line)}
        for ref in sorted(refs.glob("*.md")):
            rlines = ref.read_text(encoding="utf-8").splitlines()
            if ref.resolve() not in linked:
                out.append(f"{ref.relative_to(ROOT)}: not linked from SKILL.md")
            check_numbered_refs(ref, rlines, out)
            check_links(ref, rlines, out, skill_dir)
            check_data_arg(ref, rlines, out)
            check_ref_to_ref(ref, "\n".join(rlines), {r.name for r in refs.glob("*.md")}, out)

    check_scenarios(skill_dir, out)
    readme = ROOT / "README.md"
    if readme.exists() and f"skills/{skill_dir.name}/SKILL.md" not in readme.read_text(encoding="utf-8"):
        out.append(f"README.md: no row for {skill_dir.name} in the skills table")
    return out


def skill_of(path):
    p = Path(path).resolve()
    try:
        parts = p.relative_to(SKILLS).parts
    except ValueError:
        return None
    return SKILLS / parts[0] if parts else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="*", help="skill dirs or files in them; default: every skill")
    ap.add_argument("--hook", action="store_true", help="read a Claude Code hook event on stdin")
    a = ap.parse_args()

    if a.hook:
        try:
            path = json.load(sys.stdin).get("tool_input", {}).get("file_path") or ""
        except (json.JSONDecodeError, AttributeError):
            return 0
        d = skill_of(path)
        if d is None or not d.is_dir():
            return 0
        found = lint_skill(d)
        if found:
            print("\n".join(found), file=sys.stderr)
            return 2
        return 0

    lost = [p for p in a.paths if (d := skill_of(p)) is None or not d.is_dir()]
    if lost:
        print(f"not in a skill: {', '.join(lost)}", file=sys.stderr)
        return 2
    dirs = sorted({skill_of(p) for p in a.paths} - {None}) if a.paths \
        else sorted(d for d in SKILLS.iterdir() if d.is_dir())
    found = [f for d in dirs for f in lint_skill(d)]
    if not a.paths:
        check_scripts_take_data(ROOT / "shared", found)
    print("\n".join(found) if found else f"OK: {len(dirs)} skills")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
