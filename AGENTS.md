# AGENTS.md

Rules for developing skills in this repository, for humans and agents.

A good skill has three things: a precise description, so the agent loads it at the right moment; short instructions; checks on real tasks.

## Language

Everything in this repository is in English: skills, scripts, comments, messages, docs. The agent replies to the user in the language the user writes in.

## Layout

```
.claude-plugin/          # plugin.json, marketplace.json
.claude/settings.json    # for developing here: permissions, git push denied, lint hook after each edit
.github/workflows/       # CI: tests/ and the checks below
skills/<name>/
  SKILL.md               # the skill: loaded whole when it triggers
  references/<topic>.md  # material only some tasks need, linked from the step that needs it
  scripts/               # scripts
  assets/                # files a script copies or fills in (kicad-project)
hooks/                   # hooks.json + scripts: plugin hooks (stdlib only, fast, silent when not relevant)
shared/                  # scripts used by several skills (script_runtime.py, kicad_files.py, digikey.py…)
tools/lint_skills.py     # checks skills against the mechanical rules of this file
tools/check.sh           # every automatic check: syntax, lint, tests, plugin validate
tests/                   # unittest, stdlib only; fixtures/ with sample inputs
tests/scenarios/<name>.md  # test scenarios of each skill (see "Checking changes")
CLAUDE.md                # imports this file: Claude Code reads CLAUDE.md
```

**Shared code.** The skills are installed only together, as the plugin, so a script used by several skills lies once, in `shared/`; no copies. A tool that belongs to one skill stays there even when another one calls it (`fabsetup.py` of `kicad-fab`, used by `kicad-project`). Scripts find `shared/` from their own path (`parents[3] / "shared"`). A SKILL.md whose commands use a script from outside its folder names the place in Tools (``In `${CLAUDE_PLUGIN_ROOT}/shared/` instead of this skill's `scripts/`: …``) and allows that folder in `allowed-tools`; `tools/lint_skills.py` checks both. A change in `shared/` reaches every skill that uses it: run all tests. Look into `shared/` before writing a helper: `script_runtime.py` (data dir, keys, `run` and `die` for errors, `write_atomic`, caches), `kicad_files.py` (parse and edit KiCad text), `kicad_cli.py` (find kicad-cli and a Python with pcbnew), `part_numbers.py` (LCSC, MPN), `datasheet.py` (downloads): one implementation per task. A module is named by what it does: no `common`, no `utils`.

## Name and description

- **`name`** = folder name = command `/foragents:<name>`. Up to 64 characters: lowercase letters, digits, `-`; no `claude` or `anthropic`. Tool first, then action: `kicad-bom`, `kicad-fab-export`.
- **`description`** decides whether the agent loads the skill. Third person; what the skill does **and** when to use it, with the words people use in those situations. Up to 1024 characters; aim for 1–3 sentences, because every skill's description stays in context.
  - Bad: "Helps with footprints."
  - Good: "Creates KiCad footprints from a datasheet with the official generators. Use when a footprint is missing ("make a footprint for TPS62130", "QFN-24 land pattern") or must be checked against KLC."
- Frontmatter fields only from [Agent Skills](https://agentskills.io): `name`, `description`, `license`, `compatibility`, `metadata`, `allowed-tools`. Claude Code–specific fields only when needed, explained in the PR.

## SKILL.md

**What every run needs goes in `SKILL.md`; what only some tasks need, or what is bulky, goes in `references/<topic>.md`.** The agent should finish a typical task from `SKILL.md` alone: rules, commands, steps, report. Aim for up to ~200 lines; hard limit 500.

```markdown
---
name: kicad-example-create
description: Creates … Use when … ("…", "…").
allowed-tools: Bash(python3 ${CLAUDE_SKILL_DIR}/scripts/*)
---

# <Title>

<1–2 sentences: what the skill covers; which neighbouring skill covers the rest.>

## Terms
## Rules
### Actions
### Result
## Tools
## Workflow
## Report
```

Omit a section the skill does not need; add no others.

- **Terms**: only words with a team-specific meaning. One term per concept, used the same way in every file of the skill.
- **Rules**: numbered, numbering continuous across both groups; each starts with a **bold name** and says why. A rule that needs more than ~5 lines moves to a reference; the rule keeps one line and the link. Two groups:
  - **`### Actions`**: what the agent does and does not do: writing files, downloads, remote actions (push, tags), questions to ask, choices that belong to the owner (target library), confirmations before an irreversible step.
  - **`### Result`**: what the finished result must satisfy, checkable: dimensions, fields, names, file locations. The last item lists the checker findings that are not faults (KLC, ERC/DRC), as a table with the reason. A skill whose result needs no check (advice, search) may have no Result group.
- **Tools**: first the line that gives the full form of a command (`Commands below are short: …`, the same in every skill; `tools/lint_skills.py` checks it), then one command block per script in the short form, the default invocation first: the full paths would be an eighth of the text. After them exit codes and a `> [!WARNING]` block of pitfalls.
- **Workflow**: numbered steps; they refer to rules, do not repeat them. A step that needs a reference links it there. The last step checks the result against Rules → Result: check → fix → check again. A skill with several independent tasks (`kicad-cli`) uses one `##` section per task, each with its steps, instead of Workflow.
- **Report**: what the final message to the user contains, including the Result items not met and why.

## references/

- One file per topic, named by it: `generator-specs.md`, `pin-table.md`, `style.md`, `port.md`.
- Linked from `SKILL.md`, from the step that needs it. A reference does not send the agent to another reference: the agent may read a file reached that way only partly.
- Title: what the file is for and which step uses it. A file over 100 lines starts with a list of its sections.
- Same order as `SKILL.md`: rules first, then the material.

## Writing instructions

- Write for the agent: only what changes its actions. Not what a model already knows (general engineering, standard tool behaviour, replying in the user's language), not what `--help` or script output shows, not what another file of the skill already says.
- **Strictness matches risk.** Where many ways are fine (reviews, advice), give the goal and the criteria. Where a mistake is costly or hard to undo (writing design files, large downloads, production files), give the exact command or script.
- **One default way.** Give alternatives only as fallbacks, each with the condition for using it ("if `jlcpcb.py` fails: …").
- **Explain the reason** for every rule in one phrase: an agent that knows why handles cases the rule does not cover.
- **Few questions**: a skill asks only what the agent cannot find out (request, open repository, datasheet, a second source) and what is costly or hard to undo; a value with a clear default is applied and listed in the report. The remaining questions go in one message, before the work, each with a recommended answer.
- Imperative mood, short sentences. Requirements are checkable: "not marked `EOL`", not "reliable".
- **Refer by name, not number**: "rule **Reuse first**", `references/3d-model.md#verify`. Numbers change when items move.
- Links only to external sources, to files of the same skill, and to other skills by name.
- Mark numeric thresholds the team has not approved as a proposal.

## Scripts

- Put repeated operations in scripts: they are more reliable than instructions and cost fewer tokens.
- A script handles its own errors: a short message saying what went wrong and what to do next, and a documented exit code, never a bare traceback: `script_runtime.run(main)` turns expected failures (files, network, tools, bad input) into a message and exit 2 (`FORAGENTS_DEBUG=1` shows the traceback). Exit 2 is an error, 1 is for findings: a failure must not look like a result.
- Files of the user and caches are written with `script_runtime.write_atomic`: an interrupted run leaves the old file whole.
- Stdlib Python unless a package is unavoidable. Every dependency and every network access is listed in `SKILL.md` Tools, because some environments (the Claude API) have no network and cannot install packages.
- Read-only by default; changing anything requires an explicit flag documented in `SKILL.md` Tools and allowed by its Rules.

## Accuracy

- Verify every tool and API with a real call. Record non-obvious behavior (ignored parameters, units, empty fields) as a warning.
- Volatile data (fees, limits): no numbers, link the source.
- Do not write what is unverified, or mark it as unverified.

## Security

- No tokens, passwords, keys, internal addresses or customer data. No names of a user's own libraries as a default either: the skills are for any user, a personal default belongs into that user's memory.
- Third-party skills, scripts or code ported from them: read them in full before adding them or installing them.
- External services: public endpoints without authentication. An undocumented website API only if the team approved it, without bulk requests, with a fallback source. Approved: `kicad-bom` → jlcpcb.com/parts web API (`bom.py`: one request per part of the BOM, answers kept 6 h; fallback: `local.py`, public databases of yaqwsx/jlcparts and Bouni/kicad-jlcpcb-tools); `kicad-footprint`, `kicad-symbol` → easyeda.com part records and modules.easyeda.com STEP models (`easyeda.py`, one part per call; fallback: the datasheet); all three → LCSC datasheet pages, www.lcsc.com/datasheet (`datasheet.py`, one part per call); `kicad-footprint` → LCSC product pages and photos, www.lcsc.com/product-detail and assets.lcsc.com (an additional source for the look of a part, after the datasheet and the manufacturer; opened by the agent, one part per task; fallback: the user gives a photo).
- Official APIs with the user's own key: from the environment, else from `<data>/secrets.env` (outside the repository, `chmod 600`, written by the user; agents never read, write or print it), never into the repository; without it the script exits 2 and the skill continues without that source. Approved: `kicad-footprint`, `kicad-symbol`, `kicad-bom` → DigiKey Product Information API v4 (`digikey.py`, `DIGIKEY_CLIENT_ID`/`DIGIKEY_CLIENT_SECRET`); `kicad-project` (circuits), `kicad-symbol`, `kicad-footprint` → GitHub REST API (`github.py`, `GITHUB_TOKEN`; without it only the code search is missing).
- Manufacturer files (datasheets, drawings, STEP) are downloaded with curl_cffi's Chrome TLS fingerprint when it is set up (team decision: Molex and Würth reject plain scripts; the SessionStart hook installs it in the background, `digikey.py setup --auto`), one file per request, one part per call; else urllib. Never solve a JavaScript challenge, CAPTCHA or login, and no bulk downloads: give the user the link.
- Downloads go only to the data dir: the plugin's `${CLAUDE_PLUGIN_DATA}`, `~/.claude/plugins/data/foragents-0x12net` (persistent across plugin updates; anything inside the plugin folder is lost on update). Scripts run by hand and the tests use the same path, so there is one data dir per user. Claude Code gives `CLAUDE_PLUGIN_DATA` to hooks and substitutes `${CLAUDE_PLUGIN_DATA}` in SKILL.md, but never sets it for Bash commands. So every script takes `--data=<dir>` (`import script_runtime`: out of argv, into the environment for imported scripts and children; empty = the standard path), and the full form of the commands in every SKILL.md carries `--data="${CLAUDE_PLUGIN_DATA}"`; `tools/lint_skills.py` checks it. Never write next to scripts or into the user's working folder.
- Dependencies a script needs on every run go into the data dir from the plugin's SessionStart hook (`digikey.py setup --auto`: silent, in the background, once a day at most after a failure), with the same `--data` as the skills.
- Datasheets of parts in the task: no separate permission, with a size limit. Tools and data a task needs, up to 100 MB (proposal): no question, `--yes` in the script, named in the report. Larger (CadQuery, ~1.7 GB): only with explicit permission, and the skill's Rules forbid running it without; permission for a data set covers its later updates (`local.py update`).

## Checking changes

**Writing or reworking a skill:**

1. **Baseline**: run 2–3 real tasks without the skill and note where the agent fails. Write instructions only for those gaps.
2. **Scenarios**: at least three in `tests/scenarios/<name>.md`, each up to three lines: prompt → expected result → what to check. Add prompts that must load the skill and similar ones that must not.
3. **Fresh session**: `/reload-plugins` or a new session, then run the scenarios. Run them on every model the team uses: a smaller model (Haiku) may need more detail than Opus.

**Every change:**

1. `tools/check.sh` ends with `OK`: syntax, `tools/lint_skills.py`, unit tests, `claude plugin validate .` (warnings about `version`, `LICENSE`, icon, and `CLAUDE.md` not loaded as plugin context are fine: it is for work in this repository). Tests that need kicad-library-tools are skipped without it (`klt.py setup --yes`); CI sets it up and runs them. While you edit a skill, the hook in `.claude/settings.json` runs the lint after each edit and returns its findings.
2. The trigger prompts from the scenarios: the skill loads on the first ones and stays off on the similar ones.
3. A real task; check the result against the skill's Rules → Result.
4. A script with non-trivial logic (geometry, parsing of foreign formats, comparison) gets a test for the changed logic: a pure function on a fixture, or an end-to-end run in `tests/test_generators.py`. Wrappers around a CLI and flags get none: a real run checks them, and a test that a string is there only adds upkeep. Tests check scripts; scenarios check skills.

A new skill also gets a row in the [README.md](README.md) table. One PR — one coherent change.

## Versions and releases

The plugin is published through the team's own marketplace: the GitHub repository `0x12net/foragents` (`.claude-plugin/marketplace.json`). The history of changes is the git log: no changelog file, so commit bodies say what changed for users.

- `version` in `plugin.json` changes only in a release commit; PRs do not bump it. Claude Code updates an installed plugin by its version (Claude Code docs; not verified here), so users get changes at releases only.
- The release number follows [SemVer](https://semver.org) over the changes since the previous tag: MAJOR for a removed or renamed skill, a changed script interface or data dir layout; MINOR for a new skill or feature; PATCH for fixes and text changes.

**Release**, only on the owner's command; the agent never tags or pushes on its own:

1. On `main`, clean tree, `tools/check.sh` → `OK`.
2. `version` in `plugin.json` = `X.Y.Z`; commit `release vX.Y.Z`, its body a list of the changes since the previous tag, from the commit bodies.
3. Annotated tag on that commit: `git tag -a vX.Y.Z -m "foragents X.Y.Z"`.
4. The owner pushes the commit and the tag.

## Sources of truth

Skills follow these; when one changes, update the skills. A script ported from one names the source commit in its header.

- [0x12net/handbook](https://github.com/0x12net/handbook): team standards.
- New hardware repositories: `skills/kicad-project/assets/` and `create.py`, taken over from 0x12net/hardware-template (836d196 and its issue forms of 2026-12-27). The skills no longer read that repository: change the assets here.
- JLCPCB impedance calculator ([page](https://jlcpcb.com/pcb-impedance-calculator/)): stackups, materials and trace settings in `kicad-fab/scripts/impedance/jlc_stackups.json`, a snapshot with its date in `source`; skills do not call the calculator's API.
- [0x12net/kici](https://github.com/0x12net/kici): team KiCad CI; `kicad-cli/scripts/fab.py` ← `scripts/kicadRelease.sh`. `kicad-bom/scripts/bom.py` ← `tools/bomverifier` (JLCPCB and DigiKey only).
