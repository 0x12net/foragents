# foragents

Skills for 0x12net's AI agents: requirements and procedures for working tools.

The repository is the Claude Code plugin `foragents` from the `0x12net` marketplace. Each skill is a folder `skills/<name>/` with a `SKILL.md`.

| Skill | Contents |
|---|---|
| [kicad-bom](skills/kicad-bom/SKILL.md) | BOM of a KiCad project: stock, price, lifecycle and part numbers of every line at JLCPCB and DigiKey for a batch, filling part numbers into the schematic; choosing parts and alternatives in the JLCPCB catalog, online or in a local database with parameters |
| [kicad-repository](skills/kicad-repository/SKILL.md) | The repository around a KiCad design: which file lies where, git, versions and releases, README and changelog, file names |
| [kicad-project](skills/kicad-project/SKILL.md) | Generator of new KiCad hardware repositories (project for a JLCPCB stackup, net classes with calculated impedance, design rules, README, AGENTS.md, CI workflows; license on request), porting a design from another EDA with netlist checks, example circuits of a part from GitHub, and the team rules for the design: what the agent may change, libraries, symbol fields, style. Loaded by the `SessionStart` hook in KiCad repositories |
| [kicad-fab](skills/kicad-fab/SKILL.md) | Manufacturing parameters of a KiCad project, set and changed at any stage: JLCPCB stackups, design rules, net classes, offline impedance calculation checked against JLCPCB's calculator |
| [kicad-cli](skills/kicad-cli/SKILL.md) | KiCad 10 from the command line: ERC/DRC with report summary and a check that the custom rules load, connectivity diff of two schematics, render and exports, top and bottom board pictures for a README, local build of the production files with the team's settings, pcbnew Python notes |
| [kicad-footprint](skills/kicad-footprint/SKILL.md) | KiCad 10 footprints in the official library style, new and changed: search existing ones, generate footprints and 3D models with the official generators from a datasheet spec, KLC check, 3D render with an x-ray pin check, cross-check against the LCSC/EasyEDA footprint and its 3D model, DigiKey part data, datasheets, drawings and manufacturer STEP |
| [kicad-pcb-place](skills/kicad-pcb-place/SKILL.md) | Placement of the parts on a KiCad 10 board from a text file of steps, without routing: parts next to their pins, repeated blocks, groups shifted while the rest stands still; check against the declared needs (distances, current loops, ways of power and fast signals, isolation, plugs) with the cause of every miss; smaller outline, both faces and what holds the size; pictures, comparison of two runs, DRC; works on copies, writes the board on request |
| [kicad-schematic](skills/kicad-schematic/SKILL.md) | Circuit on a KiCad 10 sheet: parts, wires, power symbols and labels placed from an edit plan that addresses pins by name, tried on a copy first; check that every wire leaves its pin straight; view of a part of the sheet; schematic review against datasheets with a list of what ERC does not see |
| [kicad-symbol](skills/kicad-symbol/SKILL.md) | KiCad 10 schematic symbols in the official library style, new and changed: search existing ones, pin table checks, official CSV generator with hidden-pin stacks, KLC check, render, cross-check against the LCSC/EasyEDA symbol, DigiKey part data and datasheet |

## Hooks

`hooks/kicad_session.py` (`SessionStart`): when the session starts in a KiCad repository (a `*.kicad_pro` within two levels), it adds a short summary of the team's KiCad rules to the agent's context and points it to `kicad-project`. In a repository that is a KiCad library (`*.pretty`, `*.kicad_symdir`, `*.kicad_sym` within one level, no project) it points to `kicad-footprint` and `kicad-symbol` instead. Project-specific rules stay in the project's own `AGENTS.md`/`CLAUDE.md`.

`digikey.py setup --auto` (`SessionStart`, on startup): installs `curl_cffi` for manufacturer downloads into the skills' data dir, in the background and silent; nothing when it is there, a retry at most once a day after a failure.

## Installation

For all projects, from GitHub:

```sh
claude plugin marketplace add 0x12net/foragents
claude plugin install foragents@0x12net
```

The skills share scripts: install the whole plugin, a single skill folder copied elsewhere does not work.

Update: `claude plugin marketplace update 0x12net`, then `claude plugin update foragents@0x12net`; restart Claude Code. Remove: `claude plugin marketplace remove 0x12net`.

Claude applies a skill when the task matches it; explicit call: `/foragents:<name>`, e.g. `/foragents:kicad-bom`.

### From a local clone

For developing the skills: the plugin then runs from your clone, and edits apply after `/reload-plugins` or a restart of Claude Code. The marketplace is named `0x12net` either way, so remove the GitHub one first (`claude plugin marketplace remove 0x12net`).

```sh
claude plugin marketplace add ~/Documents/0x12net/foragents   # your clone
claude plugin install foragents@0x12net
```

- The skills run from the clone (`claude plugin list`: `Read from: <clone>`); `claude plugin install` still copies the folder into `~/.claude/plugins/cache/0x12net/`, unused.
- Data (tools, models, datasheets, the DigiKey key) live in `~/.claude/plugins/data/foragents-0x12net/` for every kind of install; scripts run by hand and the tests use it too. An old clone's `.local/` is no longer read: move its contents there (`mv .local/* ~/.claude/plugins/data/foragents-0x12net/`), then `klt.py setup --yes` repairs the generator venv for the new path.
- Check: ask Claude to run `klt.py status` from `kicad-footprint`; `data dir` must be `~/.claude/plugins/data/foragents-0x12net`.

### DigiKey API key

Optional: `kicad-footprint` and `kicad-symbol` use it for part data, datasheets, drawings and manufacturer STEP models. `kicad-bom` uses it for stock, price and lifecycle at DigiKey and for datasheets.

1. At [developer.digikey.com](https://developer.digikey.com) create an organization and a **production** app with the **Product Information V4** API. Its page shows the Client ID and Client Secret.
2. Write them into `secrets.env` in the plugin's data folder, readable by you only:

   ```sh
   DATA=~/.claude/plugins/data/foragents-0x12net
   mkdir -p "$DATA"
   cat > "$DATA/secrets.env" <<'EOF'
   DIGIKEY_CLIENT_ID=<client id>
   DIGIKEY_CLIENT_SECRET=<client secret>
   EOF
   chmod 600 "$DATA/secrets.env"
   ```

   The same folder for an install from GitHub or from a clone, and for scripts run by hand.
3. Check: ask Claude "find LM358DR2G on DigiKey", or in a clone `python3 shared/digikey.py --data="$DATA" part LM358DR2G`.

Manufacturer sites that reject scripts (Molex, Würth) are handled by `curl_cffi`: the plugin's `SessionStart` hook installs it into `<data>/net-venv` by itself on the first session (needs `uv` or Python's `venv`/`pip`, and PyPI). Log: `<data>/net-venv-setup.log`; by hand: `digikey.py setup --yes`.

### GitHub token

Optional, for the search of symbols, footprints and example circuits on GitHub (`kicad-symbol`, `kicad-footprint`, `kicad-project`): GitHub searches file contents only for signed-in users; without a token they find repositories and search inside a chosen one. At [github.com/settings/personal-access-tokens](https://github.com/settings/personal-access-tokens) create a fine-grained token with access to public repositories and no permissions, and add a line `GITHUB_TOKEN=<token>` to the same `secrets.env`.

Environment variables of the same names take precedence over the file (e.g. CI). Never put the key into a repository or paste it into the chat: the agent does not need to see it.

## Developing skills

Format, style, checks: [AGENTS.md](AGENTS.md).
