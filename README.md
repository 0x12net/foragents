# foragents

Skills for 0x12net's AI agents: requirements and procedures for working tools.

The repository is the Claude Code plugin `foragents` from the `0x12net` marketplace. Each skill is a folder `skills/<name>/` with a `SKILL.md`.

| Skill | Contents |
|---|---|
| [jlcpcb-parts-search](skills/jlcpcb-parts-search/SKILL.md) | Searching the JLCPCB/LCSC catalog: requirements, Basic/Extended priority, search scripts |
| [kicad-project](skills/kicad-project/SKILL.md) | Team rules for any KiCad repository: layout, what the agent may change, versions, branches and releases, libraries, README, schematic and PCB style. Loaded by the `SessionStart` hook in KiCad repositories |
| [kicad-project-create](skills/kicad-project-create/SKILL.md) | New KiCad hardware repository from the team template: stackup choice, `main.*` files, title block, README, license; porting a design from another EDA with netlist checks |
| [kicad-cli](skills/kicad-cli/SKILL.md) | KiCad 10 from the command line: ERC/DRC with report summary and a check that the custom rules load, connectivity diff of two schematics, render and exports, team fab export settings, pcbnew Python notes |
| [kicad-footprint-create](skills/kicad-footprint-create/SKILL.md) | KiCad 10 footprints in the official library style: search existing ones, generate footprints and 3D models with the official generators from a datasheet spec, KLC check, 3D render with an x-ray pin check, cross-check against the LCSC/EasyEDA footprint and its 3D model |
| [kicad-symbol-create](skills/kicad-symbol-create/SKILL.md) | KiCad 10 schematic symbols in the official library style: search existing ones, pin table checks, official CSV generator with hidden-pin stacks, KLC check, render, cross-check against the LCSC/EasyEDA symbol |

## Hooks

`hooks/kicad_session.py` (`SessionStart`): when the session starts in a KiCad repository (a `*.kicad_pro` within two levels), it adds a short summary of the team's KiCad rules to the agent's context and points it to `kicad-project`. Project-specific rules stay in the project's own `AGENTS.md`/`CLAUDE.md`.

## Installation

For all projects, from GitHub:

```sh
claude plugin marketplace add 0x12net/foragents
claude plugin install foragents@0x12net
```

Update: `claude plugin marketplace update 0x12net`, then `claude plugin update foragents@0x12net`; restart Claude Code. Remove: `claude plugin marketplace remove 0x12net`.

Claude applies a skill when the task matches it; explicit call: `/foragents:<name>`, e.g. `/foragents:jlcpcb-parts-search`.

**Developing**: add the marketplace from your clone instead (`claude plugin marketplace add <path to the clone>`); the plugin is then read from the folder, and edits apply on the next Claude Code start or after `/reload-plugins`.

## Developing skills

Format, style, checks: [AGENTS.md](AGENTS.md).
