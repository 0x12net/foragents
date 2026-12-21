# foragents

Skills for 0x12net's AI agents: requirements and procedures for working tools.

The repository is the Claude Code plugin `foragents` from the `0x12net` marketplace. Each skill is a folder `skills/<name>/` with a `SKILL.md`.

| Skill | Contents |
|---|---|
| [jlcpcb-parts-search](skills/jlcpcb-parts-search/SKILL.md) | Searching the JLCPCB/LCSC catalog: requirements, Basic/Extended priority, search scripts |
| [kicad-project](skills/kicad-project/SKILL.md) | Team rules for any KiCad repository: layout, what the agent may change, versions, branches and releases, libraries, README, schematic and PCB style. Loaded by the `SessionStart` hook in KiCad repositories |
| [kicad-project-create](skills/kicad-project-create/SKILL.md) | New KiCad hardware repository from the team template: stackup choice, `main.*` files, title block, README, license; porting a design from another EDA with netlist checks |
| [kicad-cli](skills/kicad-cli/SKILL.md) | KiCad 10 from the command line: ERC/DRC with report summary and a check that the custom rules load, connectivity diff of two schematics, render and exports, team fab export settings, pcbnew Python notes |
| [kicad-footprint-create](skills/kicad-footprint-create/SKILL.md) | KiCad 10 footprints in the official library style: search existing ones, generate footprints and 3D models with the official generators from a datasheet spec, KLC check, 3D render with an x-ray pin check, cross-check against the LCSC/EasyEDA footprint and its 3D model, DigiKey part data, datasheets, drawings and manufacturer STEP |
| [kicad-symbol-create](skills/kicad-symbol-create/SKILL.md) | KiCad 10 schematic symbols in the official library style: search existing ones, pin table checks, official CSV generator with hidden-pin stacks, KLC check, render, cross-check against the LCSC/EasyEDA symbol, DigiKey part data and datasheet |

## Hooks

`hooks/kicad_session.py` (`SessionStart`): when the session starts in a KiCad repository (a `*.kicad_pro` within two levels), it adds a short summary of the team's KiCad rules to the agent's context and points it to `kicad-project`. Project-specific rules stay in the project's own `AGENTS.md`/`CLAUDE.md`.

`digikey.py setup --auto` (`SessionStart`, on startup): installs `curl_cffi` for manufacturer downloads into the skills' data dir, in the background and silent; nothing when it is there, a retry at most once a day after a failure.

## Installation

For all projects, from GitHub:

```sh
claude plugin marketplace add 0x12net/foragents
claude plugin install foragents@0x12net
```

Update: `claude plugin marketplace update 0x12net`, then `claude plugin update foragents@0x12net`; restart Claude Code. Remove: `claude plugin marketplace remove 0x12net`.

Claude applies a skill when the task matches it; explicit call: `/foragents:<name>`, e.g. `/foragents:jlcpcb-parts-search`.

### From a local clone

For developing the skills: the plugin then runs from your clone, and edits apply after `/reload-plugins` or a restart of Claude Code. The marketplace is named `0x12net` either way, so remove the GitHub one first (`claude plugin marketplace remove 0x12net`).

```sh
claude plugin marketplace add ~/Documents/0x12net/foragents   # your clone
claude plugin install foragents@0x12net
```

- The skills run from the clone (`claude plugin list`: `Read from: <clone>`); `claude plugin install` still copies the folder into `~/.claude/plugins/cache/0x12net/`, unused.
- Data (tools, models, datasheets, the DigiKey key) live in `~/.claude/plugins/data/foragents-0x12net/` for every kind of install; scripts run by hand and the tests use it too. An old clone's `.local/` is no longer read: move its contents there (`mv .local/* ~/.claude/plugins/data/foragents-0x12net/`), then `klt.py setup --yes` repairs the generator venv for the new path.
- Check: ask Claude to run `klt.py status` from `kicad-footprint-create`; `data dir` must be `~/.claude/plugins/data/foragents-0x12net`.

### DigiKey API key

Optional: `kicad-footprint-create` and `kicad-symbol-create` use it for part data, datasheets, drawings and manufacturer STEP models. Without it they work from LCSC and the datasheet.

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
3. Check: ask Claude "find LM358DR2G on DigiKey", or in a clone `python3 skills/kicad-footprint-create/scripts/digikey.py --data="$DATA" part LM358DR2G`.

Manufacturer sites that reject scripts (Molex, Würth) are handled by `curl_cffi`: the plugin's `SessionStart` hook installs it into `<data>/net-venv` by itself on the first session (needs `uv` or Python's `venv`/`pip`, and PyPI). Log: `<data>/net-venv-setup.log`; by hand: `digikey.py setup --yes`.

Environment variables of the same names take precedence over the file (e.g. CI). Never put the key into a repository or paste it into the chat: the agent does not need to see it.

## Developing skills

Format, style, checks: [AGENTS.md](AGENTS.md).
