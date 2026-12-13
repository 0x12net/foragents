# AGENTS.md

Rules for developing skills in this repository, for humans and agents.

## Language

Everything in this repository is in English: skills, scripts, comments, messages, docs. The agent replies to the user in the language the user writes in.

## Layout

```
.claude-plugin/        # plugin.json, marketplace.json
.github/workflows/     # CI: tests/ and the checks below
skills/<name>/
  SKILL.md             # the skill
  references/          # reference material, read via a link from SKILL.md
  scripts/             # scripts
hooks/                 # hooks.json + scripts: plugin hooks (stdlib only, fast, silent when not relevant)
shared/                # source of files used by several skills (klt.py)
tools/sync_shared.py   # copies shared/ into the skills; --check in CI
tests/                 # unittest, stdlib only; fixtures/ with sample inputs
.local/                # downloads when run from the clone (datasheets/, jlcparts/…), not in git
```

**Shared code.** A skill may be installed alone, so it does not import from outside its folder: shared code is copied. Edit the source in `shared/`, then run `python3 tools/sync_shared.py`; never edit a copy in `skills/`. A new shared file gets a line in `SHARED` of that script.

## Skill format

- Folder name = `name` in the frontmatter = command `/foragents:<name>`. Lowercase letters, digits, `-`; tool first, then action: `jlcpcb-parts-search`, `kicad-fab-export`.
- `description` decides whether the agent loads the skill: what it does and when to use it, with the words people use for those situations. 1–3 sentences: all descriptions stay in context (limit 1536 characters).
- Frontmatter fields only from [Agent Skills](https://agentskills.io): `name`, `description`, `license`, `compatibility`, `metadata`, `allowed-tools`. Claude Code–specific fields only when needed, explained in the PR.
- Body sections (omit what is not needed): Terms, Requirements, Selection priority, Tools, Workflow, Output.
- `SKILL.md` up to ~300 lines, hard limit 500: it is loaded whole. Bulky reference material goes to `references/`, repeated operations to `scripts/`.

## Style

- Write for the agent: only what changes its actions. Not what a model already knows (general engineering, standard tool behaviour, replying in the user's language), not what `--help` or script output shows, not what another file of the skill already says.
- Imperative mood, short sentences. Requirements are checkable: "not marked `EOL`", not "reliable".
- Explain a non-obvious reason in one phrase.
- Mark numeric thresholds the team has not approved as a proposal.
- Links only to external sources and to files of the same skill.

## Accuracy

- Verify every tool and API with a real call. Record non-obvious behavior (ignored parameters, units, empty fields) as a warning.
- Volatile data (fees, limits): no numbers, link the source.
- Do not write what is unverified, or mark it as unverified.

## Security

- No tokens, passwords, keys, internal addresses or customer data.
- External services: public endpoints without authentication. An undocumented website API only if the team approved it, without bulk requests, with a fallback source. Approved: `jlcpcb-parts-search` → jlcpcb.com/parts web API.
- Downloads go only to the data dir: `$CLAUDE_PLUGIN_DATA` (persistent across plugin updates; a plugin copied from GitHub into the plugin cache would lose `.local/` on update), else `.local/` at the repository root. The script uses `Path(os.environ.get("CLAUDE_PLUGIN_DATA") or Path(__file__).resolve().parents[3] / ".local")`. Never write next to scripts or into the user's working folder.
- Datasheets of parts in the task: no separate permission, with a size limit. Large data (databases, catalogs, archives): only with explicit permission; the script requires `--yes` and the skill forbids running it without permission.
- Scripts are read-only by default; changing anything requires an explicit flag documented in `SKILL.md`.

## Checking changes

1. `claude plugin validate .` → `✔ Validation passed` (warnings about `version`, `LICENSE`, icon are fine).
2. `/reload-plugins`; 2–3 prompts that must load the skill and 1–2 similar ones that must not.
3. A real task; check the result against "Requirements".
4. `python3 tools/sync_shared.py --check` and `cd tests && python3 -m unittest`: tests that need kicad-library-tools are skipped without it (`klt.py setup --yes`); CI sets it up and runs them.
5. A changed script gets a test: a pure function on a fixture, or an end-to-end run in `tests/test_generators.py`.

A new skill also gets a row in the [README.md](README.md) table. One PR — one coherent change.

## Versions and releases

The plugin is published through the team's own marketplace: the GitHub repository `0x12net/foragents` (`.claude-plugin/marketplace.json`).

- `version` in `plugin.json` follows [SemVer](https://semver.org): MAJOR for a removed or renamed skill, a changed script interface or data dir layout; MINOR for a new skill or feature; PATCH for fixes and text changes.
- Bump `version` in the PR that changes what users get: Claude Code updates an installed plugin by its version (Claude Code docs; not verified here).
- A release is a tag `vX.Y.Z` on `main` equal to `version`.

## Sources of truth

Skills follow these; when one changes, update the skills. A script ported from one names the source commit in its header.

- [0x12net/handbook](https://github.com/0x12net/handbook): team standards.
- [0x12net/hardware-template](https://github.com/0x12net/hardware-template): hardware repository template; `kicad-project-create` reads its README at run time.
- [0x12net/kici](https://github.com/0x12net/kici): team KiCad CI; `kicad-cli/scripts/fab.py` ← `scripts/kicadRelease.sh`.
