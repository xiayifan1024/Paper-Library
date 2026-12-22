"""Verify the documented CLI workflow in a disposable library."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


PROJECT = Path(__file__).resolve().parents[1]


class CliTest(unittest.TestCase):
    """Run each command in a new process to exercise persisted state."""

    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.base = Path(workspace.name)
        self.root = self.base / "测试论文库"
        self.inbox = self.root / "00_待读论文"
        self.inbox.mkdir(parents=True)
        (self.root / "10_空间智能").mkdir()

    def run_cli(self, *args):
        """Run the source entry point without accessing the user's config."""
        result = subprocess.run(
            [sys.executable, PROJECT / "papers.py", *args],
            cwd=self.base,
            env={**os.environ, "PAPERS_HOME": str(self.base / "state")},
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def test_example_ingestion_and_replay(self):
        self.run_cli("config", self.root)
        self.assertEqual(self.run_cli("init")["revision"], 1)
        source = self.inbox / "example.pdf"
        source.write_bytes(b"%PDF-1.4\n%%EOF\n")
        proposals = PROJECT / "examples" / "proposals.example.json"
        batch = self.run_cli("plan", proposals)
        item, = batch["results"]
        self.assertEqual(item["action"], "add")
        target = self.root / item["target"]
        self.assertFalse(target.exists())

        plan = batch["plan"]
        self.assertEqual(self.run_cli("apply", plan)["revision"], 2)
        self.assertEqual(target.read_bytes(), source.read_bytes())
        self.assertEqual(self.run_cli("apply", plan)["state"], "already_applied")
        self.assertEqual(self.run_cli("plan", proposals)["results"][0]["action"],
                         "skip")
        self.assertEqual(self.run_cli("status", item["id"], "read")["revision"], 3)
        self.assertEqual(self.run_cli("build")["revision"], 3)
        report = self.run_cli("check", "--deep", item["id"])
        self.assertFalse(report["pending"])
        self.assertEqual(report["papers"], 1)
        self.assertEqual(report["files"][0]["hash"], "match")
        self.assertIn(item["id"], (self.root / "index.html").read_text("utf-8"))


class InstallCliTest(unittest.TestCase):
    """Try the short manual path through real source-entry processes."""

    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.base = Path(workspace.name)
        self.state = self.base / "state"
        env = mock.patch.dict(os.environ, PAPERS_HOME=str(self.state))
        env.start()
        self.addCleanup(env.stop)

    def run_process(self, *args):
        return subprocess.run(
            [sys.executable, PROJECT / "papers.py", *map(str, args)],
            cwd=self.base, capture_output=True, encoding="utf-8",
            errors="replace", check=False,
        )

    def run_cli(self, *args):
        result = self.run_process(*args)
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        return json.loads(result.stdout)

    def test_explicit_init_incremental_import_status_and_link(self):
        root = self.base / "Ordinary Papers"
        (root / "资料" / "2025").mkdir(parents=True)
        (root / "A.pdf").write_bytes(b"%PDF-1.4\nA\n%%EOF\n")
        (root / "资料" / "2025" / "B.pdf").write_bytes(
            b"%PDF-1.4\nB\n%%EOF\n")
        default = self.base / "Default"
        default.mkdir()
        self.run_cli("config", default)
        before_init = self.run_cli("--root", root, "scan", "--recursive")
        self.assertEqual(len(before_init["archive"]), 2)
        self.assertEqual(before_init["issues"], [])
        result = self.run_cli("init", root)
        self.assertEqual(result["revision"], 1)
        self.assertNotIn("state", result)
        lib_path = root / "library.json"
        first = json.loads(lib_path.read_text("utf-8"))
        self.assertEqual(len(first["papers"]), 2)
        self.assertEqual({p["reading_status"] for p in first["papers"]},
                         {"unknown"})
        self.assertEqual(
            json.loads((self.state / "config.json").read_text("utf-8")),
            {"library_root": str(default.resolve())})
        self.assertTrue((root / "index.html").is_file())
        self.assertTrue((root / "00_待读论文").is_dir())
        reused = self.run_cli("init", root)
        self.assertEqual(reused["state"], "existing")
        self.assertEqual(reused["revision"], 1)
        self.assertIn("plan-import", reused["hint"])
        self.assertEqual(json.loads(lib_path.read_text("utf-8")), first)

        c_file = root / "资料" / "2025" / "C.pdf"
        c_file.write_bytes(b"%PDF-1.4\nC\n%%EOF\n")
        listing = self.run_cli("--root", root, "scan", "--recursive")
        c_info, = [item for item in listing["archive"]
                   if item["path"] == "资料/2025/C.pdf"]
        self.assertFalse(c_info["registered"])
        self.assertEqual(listing["missing"], [])
        batch = self.run_cli("--root", root, "plan-import")
        self.assertEqual([(r["source"], r["action"]) for r in batch["results"]],
                         [("资料/2025/C.pdf", "add")])
        applied = self.run_cli("--root", root, "apply", batch["plan"])
        self.assertEqual(applied["revision"], 2)
        repeated = self.run_cli("--root", root, "plan-import")
        self.assertEqual(repeated["results"], [])
        self.assertEqual(self.run_cli("--root", root, "apply",
                                      repeated["plan"])["state"],
                         "unchanged")

        second = json.loads(lib_path.read_text("utf-8"))
        by_path = {p["files"][0]["path"]: p for p in second["papers"]}
        self.assertEqual(by_path["A.pdf"]["id"],
                         next(p["id"] for p in first["papers"]
                              if p["files"][0]["path"] == "A.pdf"))
        statuses = self.base / "statuses.json"
        statuses.write_text(json.dumps([
            {"paper_id": by_path["A.pdf"]["id"], "expected_status": "unknown",
             "status": "read", "rule": "用户指定 A 已读"},
            {"paper_id": by_path["资料/2025/B.pdf"]["id"],
             "expected_status": "unknown", "status": "skimmed",
             "rule": "用户指定 B 略读"},
        ], ensure_ascii=False), encoding="utf-8")
        status_batch = self.run_cli("--root", root, "plan-status", statuses)
        self.assertEqual([r["action"] for r in status_batch["results"]],
                         ["add", "add"])
        self.assertEqual(self.run_cli("--root", root, "apply",
                                      status_batch["plan"])["revision"],
                         3)
        links = self.base / "links.json"
        links.write_text(json.dumps([{
            "paper_id": by_path["A.pdf"]["id"],
            "links": {"project": "https://example.org/official-code"},
            "evidence": "作者官方仓库与论文标题互证",
        }], ensure_ascii=False), encoding="utf-8")
        link_batch = self.run_cli("--root", root, "plan-links", links)
        self.assertEqual(link_batch["results"][0]["action"], "add")
        self.assertEqual(self.run_cli("--root", root, "apply",
                                      link_batch["plan"])["revision"], 4)
        final = json.loads(lib_path.read_text("utf-8"))
        final_by_path = {p["files"][0]["path"]: p for p in final["papers"]}
        self.assertEqual(final_by_path["A.pdf"]["reading_status"], "read")
        self.assertEqual(final_by_path["资料/2025/B.pdf"]["reading_status"],
                         "skimmed")
        self.assertEqual(
            final_by_path["A.pdf"]["links"]["project"],
            "https://example.org/official-code")
        self.assertIn("https://example.org/official-code",
                      (root / "index.html").read_text("utf-8"))
        report = self.run_cli("--root", root, "check")
        self.assertEqual(report["issues"], [])
        self.assertEqual(report["papers"], 3)

    def test_explicit_init_conflict_preserves_page_and_exits_nonzero(self):
        root = self.base / "Papers With Page"
        root.mkdir()
        page = root / "index.html"
        page.write_bytes(b"<html>my existing page</html>")
        (root / "A.pdf").write_bytes(b"%PDF-1.4\nA\n%%EOF\n")
        result = self.run_process("init", root)
        self.assertEqual(result.returncode, 2)
        self.assertIn("index.html", result.stderr)
        self.assertEqual(page.read_bytes(), b"<html>my existing page</html>")
        self.assertFalse((root / "library.json").exists())
        self.assertFalse((self.state / "config.json").exists())
