"""Keep the single Skill entry, references and generic documentation coherent."""

import json
from pathlib import Path
import re
import shlex
import sys
import unittest


PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from paper_library import cli


SKILLS = PROJECT / "skills"
GUIDES = ("installation.md", "organization.md", "enrichment.md", "extension.md")


class SkillContractTest(unittest.TestCase):
    """Check structure and generic rules, not real Agent behaviour."""

    def test_one_skill_entry_with_four_references(self):
        entries = sorted(SKILLS.rglob("SKILL.md"))
        self.assertEqual(entries, [SKILLS / "paper-library" / "SKILL.md"])
        text = entries[0].read_text(encoding="utf-8")
        frontmatter = re.match(r"\A---\n(.*?)\n---\n", text, re.S)
        self.assertIsNotNone(frontmatter)
        self.assertIn("name: paper-library", frontmatter.group(1))
        self.assertIn("description:", frontmatter.group(1))
        references = SKILLS / "paper-library" / "references"
        for name in GUIDES:
            self.assertTrue((references / name).is_file(), name)
            self.assertIn(f"references/{name}", text)
        self.assertFalse((SKILLS / "organize-papers").exists())

    def test_generic_skill_and_new_library_rules_have_no_personal_habits(self):
        paths = list((SKILLS / "paper-library").rglob("*.md"))
        paths.append(PROJECT / "templates" / "library-readme.md")
        combined = "\n".join(path.read_text(encoding="utf-8") for path in paths)
        for personal in ("企业模型", "架构报告", "团队名", "博士期间",
                         "空间智能", "OneDrive"):
            self.assertNotIn(personal, combined)
        self.assertIn("笔记", combined)
        self.assertIn("官方", combined)
        self.assertIn("unknown", combined)

    def test_readme_has_both_paths_and_actual_commands(self):
        text = (PROJECT / "README.md").read_text(encoding="utf-8")
        self.assertIn("## 让 Agent 帮你安装", text)
        self.assertIn("## 自己安装：最短路径", text)
        self.assertIn("papers init", text)
        self.assertIn("plan-import", text)
        self.assertIn("scan --recursive", text)
        self.assertIn("plan-status", text)
        self.assertIn("plan-links", text)
        self.assertIn("只读", text)
        for excluded in ("title_status", "papers doctor", "preferences.json"):
            self.assertNotIn(excluded, text)

    def test_local_markdown_links_resolve(self):
        files = [PROJECT / "README.md", *SKILLS.rglob("*.md")]
        for path in files:
            text = path.read_text(encoding="utf-8")
            for target in re.findall(r"\[[^\]]*\]\(([^)]+)\)", text):
                if target.startswith(("http:", "https:", "#")):
                    continue
                relative = target.split("#", 1)[0]
                self.assertTrue((path.parent / relative).resolve().is_file(),
                                f"{path.name}: {target}")

    def test_skill_commands_use_explicit_roots_and_parse(self):
        """Check documented CLI calls without opening any configured library."""
        parser = cli.parser()
        commands = set()
        for path in SKILLS.rglob("*.md"):
            text = path.read_text(encoding="utf-8")
            for example in re.findall(r"`(?:python papers\.py|papers) ([^`]+)`", text):
                args = shlex.split(example)
                if args == ["--help"] or (len(args) == 2 and args[0] == "--root"):
                    continue
                with self.subTest(guide=path.name, command=example):
                    parsed = parser.parse_args(args)
                    if parsed.command == "init":
                        self.assertIsNotNone(parsed.directory)
                    else:
                        self.assertIsNotNone(parsed.root)
                    commands.add(parsed.command)
        self.assertTrue({"scan", "plan-import", "plan-status", "plan-links",
                         "apply", "check"} <= commands)

    def test_examples_match_interfaces(self):
        choices = json.loads((PROJECT / "examples" / "import-choices.example.json")
                             .read_text(encoding="utf-8"))
        self.assertEqual(set(choices), {"collections", "papers"})
        self.assertEqual(set(choices["collections"][0]), {"key", "folder"})
        self.assertTrue({"source", "collection", "title", "tags", "evidence"}
                        <= choices["papers"][0].keys())
        statuses = json.loads((PROJECT / "examples" / "statuses.example.json")
                              .read_text(encoding="utf-8"))
        self.assertEqual(len(statuses), 2)
        for item in statuses:
            self.assertEqual(set(item), {"paper_id", "expected_status",
                                         "status", "rule"})
            self.assertRegex(item["paper_id"], r"^p_[0-9a-f]{12}$")


if __name__ == "__main__":
    unittest.main()
