"""Exercise the public workflow on temporary libraries only."""

import copy
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from paper_library.inventory import check, scan
from paper_library.library import PaperLibrary
from paper_library.render import preview
from paper_library.storage import (
    CATALOG, INBOX, LibraryStorage, fingerprint, online_only,
)
from paper_library.validation import validate


FOLDER = "10_空间智能"
ID = "p_abcdef123456"


class LibraryTest(unittest.TestCase):
    """Test state transitions and failure boundaries with synthetic files."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        env = mock.patch.dict(os.environ, PAPERS_HOME=str(self.base / "work"))
        env.start()
        self.addCleanup(env.stop)
        self.root = self.base / "papers"
        self.root.mkdir()
        (self.root / FOLDER).mkdir()
        (self.root / INBOX).mkdir()
        self.storage = LibraryStorage(self.root)
        self.lib = PaperLibrary(self.storage)

    def proposal(self, name="a", content=b"test", **metadata):
        source = f"{INBOX}/{name}.pdf"
        (self.root / source).write_bytes(content)
        return {"source": source, "paper": {"title": name, "collection": "10",
                                           **metadata},
                "file": {"language": "en", "role": "original"},
                "evidence": "PDF 第一页"}

    def add_paper(self):
        self.lib.initialize()
        proposal = self.proposal(doi="https://doi.org/10.1/Ab", arxiv="2601.00001v2")
        plan, results = self.lib.plan([proposal])
        self.assertEqual(results[0]["action"], "add")
        self.lib.apply(plan)
        return self.lib.data["papers"][0]

    def test_add_append_skip_and_move(self):
        paper = self.add_paper()
        self.assertEqual(paper["reading_status"], "unread")
        self.assertEqual(paper["doi"], "10.1/ab")
        self.assertEqual(paper["arxiv"], "2601.00001")
        self.assertEqual(paper["files"][0]["version"], "v2")
        self.assertTrue((self.root / INBOX / "a.pdf").exists())
        self.lib.update_status(paper["id"], "reading")
        proposals = [self.proposal("duplicate"), self.proposal("candidate", b"v2",
                     title="a"), self.proposal("new", b"v3", arxiv="2601.00001v3")]
        path, results = self.lib.plan(proposals)
        self.assertEqual([r["action"] for r in results], ["skip", "review", "append"])
        self.lib.apply(path, move=True)
        self.assertEqual(self.lib.apply(path)["state"], "already_applied")
        self.assertFalse((self.root / proposals[-1]["source"]).exists())
        for prop in proposals[:2]:
            self.assertTrue((self.root / prop["source"]).exists())
        paper = self.lib.get_paper(paper["id"])
        self.assertEqual(paper["reading_status"], "reading")
        self.assertEqual(len(paper["files"]), 2)
        with self.lib.open_pdf(paper["id"], 1) as stream:
            self.assertEqual(stream.read(), b"v3")
        with self.lib.open_pdf(paper["id"]) as stream:
            self.assertEqual(stream.read(), b"test")

    def test_noop_and_shared_note(self):
        paper = self.add_paper()
        path, results = self.lib.plan([self.proposal("b", b"B")])
        self.lib.apply(path)
        other = results[0]["id"]
        (self.root / "会议.md").write_text("# 会议", encoding="utf-8")
        self.lib.link_note(paper["id"], "会议.md", "survey")
        self.lib.link_note(other, "会议.md")
        raw = self.lib.raw
        self.lib.link_note(other, "会议.md")
        self.lib.update_status(other, "unread")
        self.lib.build()
        self.assertEqual(raw, self.lib.raw)
        self.assertEqual(self.lib.data["notes"], [
            {"kind": "survey", "path": "会议.md", "paper_ids": [paper["id"], other]}])

    def test_identifier_conflict_and_duplicate_batch(self):
        self.add_paper()
        path, results = self.lib.plan([
            self.proposal("b", b"2", doi="10.1/b"),
            self.proposal("c", b"3", doi="10.1/b", arxiv="2601.00001"),
            self.proposal("d", b"2")])
        self.assertEqual([r["action"] for r in results], ["add", "review", "skip"])
        self.assertIn("10.1/b", results[1]["reason"])
        self.lib.apply(path)
        self.assertEqual(len(self.lib.data["papers"]), 2)

    def test_stale_and_tampered_plan(self):
        paper = self.add_paper()
        path, _ = self.lib.plan([self.proposal("b", b"B")])
        self.lib.update_status(paper["id"], "read")
        with self.assertRaisesRegex(ValueError, "过期"):
            self.lib.apply(path)
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "未修改"):
            self.lib.apply(path)
        self.assertEqual(len(self.lib.data["papers"]), 1)

    def test_lock_is_exclusive_and_released(self):
        self.lib.initialize()
        with self.storage.lock():
            with self.assertRaisesRegex(ValueError, "另一写入任务"):
                self.lib.build()
        self.assertEqual(self.lib.build()["papers"], 0)

    def test_offline_candidate_and_uncertain_translation(self):
        self.add_paper()
        same_size = self.proposal("other", b"diff")

        def fake_offline(path):
            info = fingerprint(path)
            if path.parent.name == FOLDER:
                info["state"] = "online_only"
            return info

        with mock.patch("paper_library.planner.fingerprint", fake_offline):
            path, results = self.lib.plan([same_size])
        self.assertIn("仅联机", results[0]["reason"])
        self.assertEqual(self.lib.apply(path)["state"], "unchanged")
        self.assertTrue((self.root / same_size["source"]).exists())
        _, results = self.lib.plan([self.proposal("a_zh", b"translation",
                                                  title="未知中文题目")])
        self.assertEqual(results[0]["action"], "review")

    def test_recover_preserves_changed_target(self):
        self.lib.initialize()
        proposal = self.proposal()
        path, results = self.lib.plan([proposal])
        with mock.patch.object(self.lib, "_finish", side_effect=OSError):
            with self.assertRaises(OSError):
                self.lib.apply(path, move=True)
        target = self.root / results[0]["target"]
        target.write_bytes(b"new")
        with self.assertRaisesRegex(ValueError, "保留双方"):
            PaperLibrary(self.storage).apply()
        self.assertEqual(target.read_bytes(), b"new")
        self.assertTrue((self.root / proposal["source"]).exists())

    def test_unsupported_schema_never_overwritten(self):
        self.lib.initialize()
        raw = self.lib.raw.replace(b'"schema_version": 1', b'"schema_version": 2')
        (self.root / CATALOG).write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "不支持"):
            self.lib.build()
        self.assertEqual((self.root / CATALOG).read_bytes(), raw)

    def test_changes_without_revision(self):
        self.add_paper()
        path, _ = self.lib.plan([self.proposal("b", b"2")])
        (self.root / CATALOG).write_bytes(self.lib.raw + b" ")
        with self.assertRaisesRegex(ValueError, "过期"):
            self.lib.apply(path)

    def test_destination_race_and_conflict_copy(self):
        self.lib.initialize()
        proposal = self.proposal()
        path, results = self.lib.plan([proposal])
        target = self.root / results[0]["target"]
        target.write_bytes(b"local edits")
        with self.assertRaisesRegex(ValueError, "占用"):
            self.lib.apply(path)
        path, results = self.lib.plan([proposal])
        self.assertNotEqual(str(target), str(self.root / results[0]["target"]))
        (self.root / "library-PC.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "冲突副本"):
            self.lib.apply(path)
        self.assertEqual(target.read_bytes(), b"local edits")

    def test_changed_source_same_fingerprint(self):
        self.lib.initialize()
        proposal = self.proposal()
        path, _ = self.lib.plan([proposal])
        file = self.root / proposal["source"]
        stamp = file.stat().st_mtime_ns
        file.write_bytes(b"edit")
        os.utime(file, ns=(stamp, stamp))
        with self.assertRaisesRegex(ValueError, "内容变化"):
            self.lib.apply(path, move=True)
        self.assertTrue(file.exists())

    def test_recover_before_commit(self):
        self.lib.initialize()
        path, _ = self.lib.plan([self.proposal()])
        with mock.patch.object(self.storage, "write_json", side_effect=OSError):
            with self.assertRaises(OSError):
                self.lib.apply(path)
        self.assertEqual(len(self.lib.data["papers"]), 0)
        restarted = PaperLibrary(self.storage)
        restarted.apply()
        self.assertEqual(len(restarted.data["papers"]), 1)
        self.assertEqual(len(list((self.root / FOLDER).iterdir())), 1)
        self.assertEqual(restarted.apply()["state"], "idle")

    def test_recover_after_commit(self):
        self.lib.initialize()
        proposal = self.proposal()
        path, _ = self.lib.plan([proposal])
        with mock.patch.object(self.lib, "_finish", side_effect=OSError):
            with self.assertRaises(OSError):
                self.lib.apply(path, move=True)
        revision = self.lib.data["revision"]
        self.assertTrue((self.root / proposal["source"]).exists())
        self.assertEqual(PaperLibrary(self.storage).apply()["revision"], revision)
        self.assertFalse((self.root / proposal["source"]).exists())

    def test_failed_build_preserves_page(self):
        paper = self.add_paper()
        index = self.root / "index.html"
        before = index.read_bytes()
        with mock.patch("paper_library.render.atomic_write", side_effect=OSError):
            result = self.lib.update_status(paper["id"], "read")
        self.assertIn("warning", result)
        self.assertEqual(index.read_bytes(), before)
        self.lib.build()
        self.assertNotEqual(index.read_bytes(), before)

    def test_offline_and_deep_check(self):
        paper = self.add_paper()
        self.assertTrue(online_only(mock.Mock(st_file_attributes=0x400000)))
        with mock.patch("paper_library.storage.online_only", return_value=True):
            with mock.patch("pathlib.Path.open", autospec=True,
                            side_effect=AssertionError("unexpected content read")):
                self.assertEqual(scan(self.storage, self.lib.data)["archive"][0][
                    "state"], "online_only")
                self.assertFalse(check(self.storage, self.lib.data)["issues"])
        original = Path.open

        def no_pdf(path, *args, **kwargs):
            if path.suffix.lower() == ".pdf":
                raise AssertionError("unexpected PDF read")
            return original(path, *args, **kwargs)

        with mock.patch.object(Path, "open", no_pdf):
            self.lib.build()
        target = self.root / paper["files"][0]["path"]
        target.write_bytes(b"changed")
        report = check(self.storage, self.lib.data, [paper["id"]])
        self.assertEqual(report["files"][0]["hash"], "mismatch")
        target.unlink()
        report = check(self.storage, self.lib.data)
        self.assertEqual(report["files"][0]["state"], "missing")
        self.assertEqual(len(self.lib.data["papers"]), 1)

    def test_move_library_and_unavailable_root(self):
        paper = self.add_paper()
        other = self.base / "new"
        shutil.copytree(self.root, other)
        migrated = PaperLibrary(LibraryStorage(other))
        migrated.build()
        self.assertEqual(self.lib.raw, migrated.raw)
        self.root.rename(self.base / "disconnected")
        with self.assertRaises((ValueError, OSError)):
            self.lib.update_status(paper["id"], "read")
        self.assertFalse(self.root.exists())

    def test_validation_and_traversal(self):
        self.add_paper()
        for relative in ("../escape", "C:/escape", "x/../b", "/bad", "AUX.pdf",
                         "x\\bad", "a//b", "file:stream", "name."):
            with self.subTest(relative=relative), self.assertRaises(ValueError):
                self.storage.path(relative)
        for key, value in [("schema_version", 2), ("revision", False),
                           ("unknown", 1), ("collections", {}),
                           ("notes", [{"paper_ids": [ID], "path": "n.md",
                                       "kind": "reading"}])]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate(self.storage, {**self.lib.data, key: value})
        data = copy.deepcopy(self.lib.data)
        paper = copy.deepcopy(data["papers"][0])
        paper["id"] = ID
        paper["files"][0]["path"] = FOLDER + "/A.PDF"
        data["papers"].append(paper)
        with self.assertRaisesRegex(ValueError, "路径重复"):
            validate(self.storage, data)

    def test_markdown_and_script_escape(self):
        self.lib.initialize()
        path, results = self.lib.plan([self.proposal(title="</script><script>alert(1)")])
        self.lib.apply(path)
        note = "notes/test.md"
        (self.root / "notes").mkdir()
        (self.root / note).write_text(
            "---\ntitle: old\n---\n# Note\n\n<script>bad()</script>\n\n"
            "![ok](<../图 片.png>) ![no](../../secret.png) "
            "[x](javascript:alert(1)) [x](https://example.com)\n\n"
            "| a | b |\n|---|---|\n| 1 | 2 |\n\n`code`", encoding="utf-8")
        html = preview(self.storage, note)
        self.assertIn("<table>", html)
        self.assertIn("%E5%9B%BE%20%E7%89%87.png", html)
        self.assertNotIn("secret.png", html)
        self.assertNotIn("<script>", html)
        self.assertNotIn("href=", html)
        self.lib.link_note(results[0]["id"], note)
        html = (self.root / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("</script><script>alert", html)

    def test_readonly_migration_and_archive(self):
        for name in ("Bench", "Bench_zh"):
            (self.root / FOLDER / (name + ".pdf")).touch()
        assets = self.root / FOLDER / "notes" / "Bench" / "assets"
        assets.mkdir(parents=True)
        (assets / "table.pdf").touch()
        (assets / "skip.md").touch()
        (assets.parent / "实验方案.md").touch()
        self.proposal()
        readme = self.root / "README.md"
        text = (f"- [Bench](<{FOLDER}/Bench.pdf>) — 说明\n"
                f"- [Bench（中文版本）](<{FOLDER}/Bench_zh.pdf>) — 中文版本\n"
                "| Bench | NeurIPS2026-Workshop-ML | 论文集 |\n")
        readme.write_text(text, encoding="utf-8")
        old = readme.read_bytes()
        path, report = self.lib.migration_plan()
        self.assertEqual((report["papers"], report["files"], report["notes"],
                          len(report["inbox"])), (1, 2, 1, 1))
        self.assertFalse((self.root / CATALOG).exists())
        self.lib.apply(path, replace_readme=True)
        self.assertEqual((self.root / "README.legacy.md").read_bytes(), old)
        self.assertEqual(self.lib.data["papers"][0]["reading_status"], "unknown")
        self.assertEqual(self.lib.data["papers"][0]["publication"]["kind"], "workshop")
        self.assertEqual(self.lib.data["notes"][0]["kind"], "experiment")

    def test_link_enrichment_preserves_user_data(self):
        self.lib.initialize()
        initial = self.proposal(links={"paper": "https://example.org/original"})
        path, _ = self.lib.plan([initial])
        self.lib.apply(path)
        paper = self.lib.data["papers"][0]
        proposal = {
            "paper_id": paper["id"],
            "links": {"paper": "https://example.org/other",
                      "project": "https://example.org/code"},
            "evidence": "作者项目页与论文标题匹配",
        }
        path, results = self.lib.plan_links([proposal])
        self.assertEqual([r["action"] for r in results], ["review", "add"])
        self.assertNotIn("project", paper["links"])
        self.lib.apply(path)
        updated = self.lib.get_paper(paper["id"])
        self.assertEqual(updated["links"]["paper"], "https://example.org/original")
        self.assertEqual(updated["links"]["project"], proposal["links"]["project"])
        self.assertEqual(updated["reading_status"], paper["reading_status"])
        path, _ = self.lib.plan_links([proposal])
        self.assertEqual(self.lib.apply(path)["state"], "unchanged")
        for value in ("javascript:alert(1)", "https://user@host/", "https:///"):
            proposal["links"]["project"] = value
            with self.assertRaises(ValueError):
                self.lib.plan_links([proposal])

    def test_migration_discrepancy(self):
        (self.root / "README.md").write_text(
            f"- [Missing](<{FOLDER}/Missing.pdf>) — 合成缺失条目\n",
            encoding="utf-8")
        (self.root / FOLDER / "unlisted.pdf").touch()
        path, report = self.lib.migration_plan()
        self.assertIsNone(path)
        self.assertEqual(report["missing"], [FOLDER + "/Missing.pdf"])
        self.assertEqual(report["unlisted"], [FOLDER + "/unlisted.pdf"])
