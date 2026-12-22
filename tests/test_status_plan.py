"""Batch status previews use one optimistic catalog revision."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from paper_library.library import PaperLibrary
from paper_library.storage import LibraryStorage


class StatusPlanTest(unittest.TestCase):
    """Exercise preview, apply, stale and recovery boundaries."""

    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.base = Path(workspace.name)
        env = mock.patch.dict(os.environ, PAPERS_HOME=str(self.base / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.root = self.base / "papers"
        self.root.mkdir()
        for name, content in (("A.pdf", b"A"), ("B.pdf", b"B")):
            (self.root / name).write_bytes(b"%PDF-1.4\n" + content + b"\n%%EOF\n")
        self.lib = PaperLibrary(LibraryStorage(self.root))
        plan, results = self.lib.plan_import()
        self.lib.apply(plan)
        self.ids = {p["title"]: p["id"] for p in self.lib.data["papers"]}

    def entry(self, title, expected, status, rule="用户说明"):
        return {"paper_id": self.ids[title], "expected_status": expected,
                "status": status, "rule": rule}

    def test_batch_preview_is_one_revision_and_noop_keeps_revision(self):
        revision = self.lib.data["revision"]
        before = self.lib.raw
        plan, results = self.lib.plan_status([
            self.entry("A", "unknown", "read", "用户明确 A 已读"),
            self.entry("B", "unknown", "skimmed", "用户指定 B 略读"),
        ])
        self.assertEqual([item["action"] for item in results], ["add", "add"])
        self.assertEqual(results[0]["previous_status"], "unknown")
        self.assertEqual(results[0]["status"], "read")
        self.assertEqual(self.lib.raw, before)
        result = self.lib.apply(plan)
        self.assertEqual(result["revision"], revision + 1)
        self.assertEqual(self.lib.data["revision"], revision + 1)
        by_title = {p["title"]: p for p in self.lib.data["papers"]}
        self.assertEqual(by_title["A"]["reading_status"], "read")
        self.assertEqual(by_title["B"]["reading_status"], "skimmed")
        self.assertEqual(self.lib.apply(plan)["state"], "already_applied")
        self.assertEqual(self.lib.data["revision"], revision + 1)

        skip_plan, skipped = self.lib.plan_status([
            self.entry("A", "read", "read"),
            self.entry("B", "skimmed", "skimmed"),
        ])
        self.assertEqual([item["action"] for item in skipped], ["skip", "skip"])
        self.assertEqual(self.lib.apply(skip_plan)["state"], "unchanged")
        self.assertEqual(self.lib.data["revision"], revision + 1)

    def test_expected_mismatch_unknown_and_invalid_do_not_overwrite(self):
        revision = self.lib.data["revision"]
        plan, results = self.lib.plan_status([
            self.entry("A", "unread", "read"),
            self.entry("B", "unknown", "read"),
            {"paper_id": "p_000000000000", "expected_status": "unknown",
             "status": "read", "rule": "找不到"},
            "not an object",
        ])
        self.assertEqual([item["action"] for item in results],
                         ["review", "add", "review", "review"])
        self.assertEqual(results[0]["reason"], "预期状态不符")
        self.assertEqual(results[0]["current_status"], "unknown")
        self.assertEqual(self.lib.apply(plan)["revision"], revision + 1)
        by_title = {p["title"]: p for p in self.lib.data["papers"]}
        self.assertEqual(by_title["A"]["reading_status"], "unknown")
        self.assertEqual(by_title["B"]["reading_status"], "read")
        self.assertEqual(self.lib.apply(plan)["state"], "already_applied")
        self.assertEqual(self.lib.data["revision"], revision + 1)
        invalid_plan, invalid = self.lib.plan_status([
            self.entry("B", "read", "teleported", "非法"),
        ])
        self.assertEqual(invalid[0]["action"], "review")
        self.assertEqual(invalid[0]["reason"], "阅读状态无效")
        self.assertEqual(self.lib.apply(invalid_plan)["state"], "unchanged")
        self.assertEqual(self.lib.data["revision"], revision + 1)

    def test_conflicting_duplicate_entries_both_review(self):
        revision = self.lib.data["revision"]
        before = self.lib.raw
        plan, results = self.lib.plan_status([
            self.entry("A", "unknown", "read", "规则一"),
            self.entry("A", "unknown", "skimmed", "规则二"),
        ])
        self.assertEqual([item["action"] for item in results],
                         ["review", "review"])
        self.assertTrue(all("重复或矛盾" in item["reason"] for item in results))
        self.assertEqual(self.lib.apply(plan)["state"], "unchanged")
        self.assertEqual(self.lib.raw, before)
        self.assertEqual(self.lib.data["revision"], revision)

    def test_empty_list_is_unchanged(self):
        revision = self.lib.data["revision"]
        plan, results = self.lib.plan_status([])
        self.assertEqual(results, [])
        self.assertEqual(self.lib.apply(plan)["state"], "unchanged")
        self.assertEqual(self.lib.data["revision"], revision)

    def test_non_list_file_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "JSON 数组"):
            self.lib.plan_status({"paper_id": self.ids["A"]})

    def test_stale_status_plan_cannot_overwrite_later_link_edit(self):
        plan, _ = self.lib.plan_status([
            self.entry("A", "unknown", "read"),
        ])
        link_plan, _ = self.lib.plan_links([{
            "paper_id": self.ids["A"],
            "links": {"project": "https://example.org/official"},
            "evidence": "作者官方仓库",
        }])
        self.lib.apply(link_plan)
        revision = self.lib.data["revision"]
        raw = self.lib.raw
        with self.assertRaisesRegex(ValueError, "过期"):
            self.lib.apply(plan)
        self.assertEqual(self.lib.raw, raw)
        self.assertEqual(self.lib.data["revision"], revision)
        paper = self.lib.get_paper(self.ids["A"])
        self.assertEqual(paper["links"]["project"],
                         "https://example.org/official")
        self.assertEqual(paper["reading_status"], "unknown")

    def test_batch_commit_recovers_once_after_finish_failure(self):
        revision = self.lib.data["revision"]
        plan, _ = self.lib.plan_status([
            self.entry("A", "unknown", "read"),
            self.entry("B", "unknown", "reading"),
        ])

        def fail_once(task_plan, task):
            raise OSError("simulated interruption")

        with mock.patch.object(self.lib, "_finish", side_effect=fail_once):
            with self.assertRaises(OSError):
                self.lib.apply(plan)
        self.assertTrue(self.lib.pending.exists())
        self.assertEqual(self.lib.data["revision"], revision + 1)
        restarted = PaperLibrary(self.lib.storage)
        result = restarted.apply()
        self.assertEqual(result["revision"], revision + 1)
        self.assertFalse(restarted.pending.exists())
        states = {p["title"]: p["reading_status"] for p in restarted.data["papers"]}
        self.assertEqual(states, {"A": "read", "B": "reading"})


if __name__ == "__main__":
    unittest.main()
