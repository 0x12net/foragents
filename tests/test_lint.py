import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from util import ROOT

spec = importlib.util.spec_from_file_location("lint_skills", ROOT / "tools/lint_skills.py")
lint = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lint)

GOOD = """---
name: demo-skill
description: Does a demo thing. Use when the user asks for a demo ("show a demo").
---

# Demo

Covers demos.

## Terms

## Rules

### Actions

1. **Ask first**: ask the owner, because it is theirs.

### Result

2. **Small**: under 1 mm, see [topic.md](references/topic.md#details).

## Tools

## Workflow

1. Check against rule **Small**.

## Report
"""

TOPIC = "# Topic\n\n## Details\n\nText.\n"


class Lint(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.skill = root / "skills" / "demo-skill"
        (self.skill / "references").mkdir(parents=True)
        (self.skill / "SKILL.md").write_text(GOOD)
        (self.skill / "references" / "topic.md").write_text(TOPIC)
        (root / "README.md").write_text("| [demo-skill](skills/demo-skill/SKILL.md) | demo |\n")
        (root / "tests" / "scenarios").mkdir(parents=True)
        self.scenarios = root / "tests" / "scenarios" / "demo-skill.md"
        self.scenarios.write_text("# demo-skill\n\n1. a\n2. b\n3. c\n\nLoads: x\nStays off: y\n")
        patcher = mock.patch.multiple(lint, ROOT=root, SKILLS=root / "skills")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def edit(self, old, new, file="SKILL.md"):
        p = self.skill / file
        p.write_text(p.read_text().replace(old, new))

    def findings(self):
        return "\n".join(lint.lint_skill(self.skill))

    def test_good_skill_is_clean(self):
        self.assertEqual(self.findings(), "")

    def test_numbered_reference(self):
        self.edit("rule **Small**", "rule 2")
        self.assertIn("by number", self.findings())

    def test_numbers_in_code_blocks_are_ignored(self):
        self.edit("## Report", "## Report\n\n```\nrule 2\n```")
        self.assertEqual(self.findings(), "")

    def test_section_order_and_unknown_section(self):
        self.edit("## Tools\n", "## Extra\n\n## Tools\n")
        self.assertIn("'Extra' is not in the template", self.findings())
        self.edit("## Report", "## Terms2")
        self.edit("## Terms\n", "## Report\n")
        self.assertIn("out of order", self.findings())

    def test_rule_groups(self):
        self.edit("### Actions", "### Editing")
        self.assertIn("'Editing' must be one of", self.findings())

    def test_links(self):
        self.edit("#details", "#nothing")
        self.assertIn("missing heading", self.findings())
        self.edit("references/topic.md#nothing", "references/gone.md")
        out = self.findings()
        self.assertIn("missing file", out)
        self.assertIn("topic.md: not linked from SKILL.md", out)

    def test_reference_links_reference(self):
        (self.skill / "references" / "other.md").write_text("# Other\n")
        self.edit("Text.", "See [other](other.md).", "references/topic.md")
        self.assertIn("a reference links another reference", self.findings())

    def test_frontmatter(self):
        self.edit("name: demo-skill", "name: claude-demo")
        out = self.findings()
        self.assertIn("differs from the folder name", out)
        self.assertIn("must not contain 'claude'", out)
        self.edit("Use when", "Handy for")
        self.assertIn("does not say when", self.findings())

    def test_folded_description_is_measured(self):
        self.edit("description: Does", "description: >\n  " + "long " * 210 + "\n  Does")
        self.assertIn("limit 1024", self.findings())

    def test_scenarios(self):
        self.scenarios.write_text("1. a\n2. b\n\nLoads: x\n")
        out = self.findings()
        self.assertIn("2 scenarios", out)
        self.assertIn("no 'Stays off:'", out)
        self.scenarios.unlink()
        self.assertIn("missing", self.findings())

    def test_reference_named_in_a_reference(self):
        (self.skill / "references" / "other.md").write_text("# Other\n\nThen follow topic.md.\n")
        self.assertIn("other.md: sends the agent to topic.md", self.findings())

    def test_script_without_data(self):
        self.edit("## Tools\n", '## Tools\n\n```sh\npython3 "${CLAUDE_SKILL_DIR}/scripts/sub/x.py" go\n```\n')
        self.assertIn("script command without", self.findings())

    def test_full_form_once(self):
        self.edit("## Tools\n", "## Tools\n\n```sh\nx.py go\n```\n")
        self.assertIn("without their full form", self.findings())
        self.edit("## Tools\n", "## Tools\n\n" + lint.FULL_FORM + "\n")
        (self.skill / "scripts").mkdir()
        (self.skill / "scripts" / "x.py").write_text("")
        self.assertEqual(self.findings(), "")
        self.edit("x.py go", 'python3 ${CLAUDE_SKILL_DIR}/scripts/x.py --data="${CLAUDE_PLUGIN_DATA}" go')
        self.assertIn("2 commands with the full path", self.findings())

    def test_script_of_another_folder(self):
        root = Path(self.tmp.name)
        (root / "shared").mkdir()
        (root / "shared" / "y.py").touch()
        (self.skill / "scripts").mkdir()
        (self.skill / "scripts" / "x.py").touch()
        self.edit("## Tools\n", "## Tools\n\n" + lint.FULL_FORM + "\n\n```sh\nx.py go\ny.py go\n```\n")
        self.assertIn("y.py is not in the skill's scripts/", self.findings())
        self.edit("```sh\n", f"In `{lint.SHARED_DIR}` instead of this skill's `scripts/`: `y.py`.\n\n```sh\n")
        self.assertIn("allowed-tools lacks", self.findings())
        self.edit("---\n\n# Demo", f"allowed-tools: Bash(python3 {lint.SHARED_DIR}*)\n---\n\n# Demo")
        self.assertEqual(self.findings(), "")
        (root / "shared" / "y.py").unlink()
        self.assertIn("y.py is not in ${CLAUDE_PLUGIN_ROOT}/shared/", self.findings())

    def test_unknown_path_is_an_error(self):
        with mock.patch("sys.argv", ["lint", "nonsense/path"]), redirect_stderr(io.StringIO()):
            self.assertEqual(lint.main(), 2)

    def test_hook_exit_codes(self):
        def run(path):
            with mock.patch("sys.stdin", io.StringIO(json.dumps({"tool_input": {"file_path": str(path)}}))), \
                    mock.patch("sys.argv", ["lint", "--hook"]), redirect_stderr(io.StringIO()) as err:
                return lint.main(), err.getvalue()
        self.assertEqual(run(self.skill / "SKILL.md")[0], 0)
        self.assertEqual(run(Path(self.tmp.name) / "README.md")[0], 0)  # not a skill file
        self.edit("rule **Small**", "rule 2")
        code, err = run(self.skill / "SKILL.md")
        self.assertEqual(code, 2)
        self.assertIn("by number", err)


if __name__ == "__main__":
    unittest.main()
