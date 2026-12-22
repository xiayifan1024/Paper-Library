"""Regression tests for protected pages, recursive inventory and in-place import."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from paper_library.inventory import scan
from paper_library.library import PaperLibrary
from paper_library.storage import CATALOG, INBOX, LibraryStorage, file_hash, fingerprint


def pdf(content):
    return b"%PDF-1.4\n" + content + b"\n%%EOF\n"


class TempLibraryTest(unittest.TestCase):
    """Create only disposable libraries with isolated private state."""

    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.base = Path(workspace.name)
        env = mock.patch.dict(os.environ, PAPERS_HOME=str(self.base / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.root = self.base / "papers"
        self.root.mkdir()

    def library(self):
        return PaperLibrary(LibraryStorage(self.root))

    def place(self, relative, content):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            content = content.encode("utf-8")
        path.write_bytes(content)
        return path

    def originals(self):
        return {
            path.relative_to(self.root).as_posix(): (
                path.read_bytes(), path.stat().st_mtime_ns)
            for path in self.root.rglob("*.pdf")
        }


class PageProtectionTest(TempLibraryTest):
    """Existing pages are never replaced unless their owner is known."""

    def test_init_keeps_unrelated_page_and_writes_nothing(self):
        page = self.place("index.html", b"<html><body>my own page</body></html>")
        self.place("A.pdf", pdf(b"A"))
        original = page.read_bytes()
        with self.assertRaisesRegex(ValueError, "原网页另存"):
            self.library().initialize_at()
        self.assertEqual(page.read_bytes(), original)
        self.assertFalse((self.root / CATALOG).exists())
        self.assertFalse((self.root / INBOX).exists())

    def test_preview_then_page_conflict_stops_before_catalog(self):
        source = self.place("资料/2025/A.pdf", pdf(b"A"))
        original = source.read_bytes()
        lib = self.library()
        path, results = lib.plan_import()
        self.assertEqual([item["action"] for item in results], ["add"])
        self.assertFalse((self.root / CATALOG).exists())
        page = self.place("index.html", b"<html>unrelated page</html>")
        with self.assertRaisesRegex(ValueError, "原文件已保留"):
            lib.apply(path)
        self.assertEqual(page.read_bytes(), b"<html>unrelated page</html>")
        self.assertFalse((self.root / CATALOG).exists())
        self.assertEqual(source.read_bytes(), original)
        self.assertFalse((self.root / "01_未分类").exists())

    def test_migration_refuses_unrelated_page(self):
        self.place("10_主题/A.pdf", pdf(b"A"))
        self.place("README.md", "- [A](<10_主题/A.pdf>) — 说明\n")
        (self.root / INBOX).mkdir()
        page = self.place("index.html", b"<html>mine</html>")
        with self.assertRaisesRegex(ValueError, "index.html"):
            self.library().migration_plan()
        self.assertEqual(page.read_bytes(), b"<html>mine</html>")
        self.assertFalse((self.root / CATALOG).exists())

    def test_build_and_status_keep_unknown_page_untouched(self):
        self.place("A.pdf", pdf(b"A"))
        lib = self.library()
        lib.initialize_at()
        paper_id = lib.data["papers"][0]["id"]
        before = lib.raw
        page = self.place("index.html", b"<html>manual notes page</html>")
        with self.assertRaisesRegex(ValueError, "并非由 Paper Library 生成"):
            lib.build()
        with self.assertRaisesRegex(ValueError, "并非由 Paper Library 生成"):
            lib.update_status(paper_id, "read")
        self.assertEqual(page.read_bytes(), b"<html>manual notes page</html>")
        self.assertEqual((self.root / CATALOG).read_bytes(), before)

    def test_generated_page_can_be_rebuilt(self):
        self.place("A.pdf", pdf(b"A"))
        lib = self.library()
        lib.initialize_at()
        page = self.root / "index.html"
        first = page.read_bytes()
        self.assertIn(b'<script type="application/json" id="catalog">', first)
        result = lib.build()
        self.assertEqual(result["papers"], 1)
        self.assertEqual(result["revision"], 1)
        paper_id = lib.data["papers"][0]["id"]
        lib.update_status(paper_id, "read")
        payload = page.read_text(encoding="utf-8").split(
            '<script type="application/json" id="catalog">', 1)[1].split(
            "</script>", 1)[0]
        self.assertEqual(json.loads(payload)["papers"][0]["reading_status"], "read")

class RecursiveScanTest(TempLibraryTest):
    """The same walker exposes nested PDFs without reading online files."""

    def test_default_and_recursive_views(self):
        self.place("A.pdf", pdf(b"A"))
        self.place("资料/2025/B.pdf", pdf(b"B"))
        self.place(INBOX + "/待处理.pdf", pdf(b"inbox"))
        storage = LibraryStorage(self.root)
        light = scan(storage, None)
        self.assertEqual(light["archive"], [])
        self.assertEqual([item["path"] for item in light["inbox"]],
                         [INBOX + "/待处理.pdf"])
        deep = scan(storage, None, recursive=True)
        paths = {item["path"] for item in deep["archive"]}
        self.assertEqual(paths, {"A.pdf", "资料/2025/B.pdf"})
        self.assertEqual([item["path"] for item in deep["inbox"]],
                         [INBOX + "/待处理.pdf"])
        self.assertNotIn(INBOX + "/待处理.pdf", paths)

    def test_registered_nested_file_is_not_missing_and_new_file_is_opt_in(self):
        self.place("A.pdf", pdf(b"A"))
        self.place("资料/2025/B.pdf", pdf(b"B"))
        lib = self.library()
        path, _ = lib.plan_import()
        lib.apply(path)
        self.place("资料/2025/C.pdf", pdf(b"C"))
        light = scan(lib.storage, lib.data)
        self.assertIn("资料/2025/B.pdf", [item["path"] for item in light["archive"]])
        self.assertNotIn("资料/2025/C.pdf", [item["path"] for item in light["archive"]])
        self.assertEqual(light["missing"], [])
        deep = scan(lib.storage, lib.data, recursive=True)
        self.assertIn("资料/2025/C.pdf", [item["path"] for item in deep["archive"]])
        self.assertFalse(next(item for item in deep["archive"]
                              if item["path"] == "资料/2025/C.pdf")["registered"])

    def test_caches_and_inbox_are_not_imported(self):
        self.place("A.pdf", pdf(b"A"))
        self.place("__pycache__/x.pdf", pdf(b"cache"))
        self.place("node_modules/pkg/y.pdf", pdf(b"module"))
        self.place("assets/z.pdf", pdf(b"asset"))
        self.place(".hidden/h.pdf", pdf(b"hidden"))
        self.place(INBOX + "/待处理.pdf", pdf(b"inbox"))
        inventory = scan(LibraryStorage(self.root), None, recursive=True)
        self.assertEqual([item["path"] for item in inventory["archive"]],
                         ["A.pdf"])
        self.assertEqual([item["path"] for item in inventory["inbox"]],
                         [INBOX + "/待处理.pdf"])
        self.assertEqual(inventory["incomplete"], [])

    def test_nested_tool_checkout_is_skipped(self):
        self.place("A.pdf", pdf(b"A"))
        tool = self.root / "PaperTool"
        (tool / "src" / "paper_library").mkdir(parents=True)
        (tool / "papers.py").write_text("# sentinel\n", encoding="utf-8")
        (tool / "pyproject.toml").write_text(
            'name = "paper-library-local"\n', encoding="utf-8")
        (tool / "docs.pdf").write_bytes(pdf(b"tool cache"))
        inventory = scan(LibraryStorage(self.root), None, recursive=True)
        self.assertEqual([item["path"] for item in inventory["archive"]],
                         ["A.pdf"])

    def test_online_only_is_reported_without_opening_pdf(self):
        self.place("A.pdf", pdf(b"A"))
        self.place("资料/B.pdf", pdf(b"B"))
        storage = LibraryStorage(self.root)
        original = Path.open

        def no_pdf(path, *args, **kwargs):
            if path.suffix.lower() == ".pdf":
                raise AssertionError("unexpected PDF read")
            return original(path, *args, **kwargs)

        with mock.patch("paper_library.storage.online_only", return_value=True):
            with mock.patch.object(Path, "open", no_pdf):
                lib = PaperLibrary(storage)
                inventory = scan(storage, None, recursive=True)
                path, results = lib.plan_import()
        self.assertEqual({item["state"] for item in inventory["archive"]},
                         {"online_only"})
        self.assertEqual([item["action"] for item in results],
                         ["review", "review"])
        self.assertIn("仅联机", results[0]["reason"])
        plan = json.loads(Path(path).read_bytes())
        self.assertEqual(plan["catalog"]["papers"], [])
        with mock.patch("paper_library.storage.online_only", return_value=True):
            with mock.patch.object(Path, "open", no_pdf):
                self.assertEqual(lib.apply(path)["revision"], 1)
        self.assertEqual(lib.data["papers"], [])

    def test_scan_without_isjunction_skips_mount_points_only(self):
        """Model Windows Python 3.11 without creating a real junction."""
        self.place("linked/other.pdf", pdf(b"outside"))
        self.place("folder/local.pdf", pdf(b"local"))
        original = Path.lstat

        def metadata(path):
            info = original(path)
            tag = 0xA0000003 if path.name == "linked" else 0
            return mock.Mock(st_mode=info.st_mode, st_reparse_tag=tag)

        windows = mock.Mock(name="Windows without isjunction")
        windows.name = "nt"
        windows.path.isjunction = None
        with mock.patch("paper_library.inventory.os", windows), \
                mock.patch("paper_library.inventory.stat.IO_REPARSE_TAG_MOUNT_POINT",
                           0xA0000003, create=True), \
                mock.patch.object(Path, "lstat", metadata):
            report = scan(LibraryStorage(self.root), None, recursive=True)
        self.assertEqual([item["path"] for item in report["archive"]],
                         ["folder/local.pdf"])
        self.assertEqual([item["path"] for item in report["skipped"]], ["linked"])

    def test_directory_junction_to_outside_is_skipped(self):
        self.place("A.pdf", pdf(b"A"))
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "secret.pdf").write_bytes(pdf(b"outside"))
        link = self.root / "linked"
        try:
            if os.name == "nt":
                made = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(link), str(outside)],
                    capture_output=True, check=False)
            else:
                link.symlink_to(outside, target_is_directory=True)
                made = mock.Mock(returncode=0)
        except OSError as exc:
            self.skipTest(f"cannot create directory link: {exc}")
        if made.returncode:
            self.skipTest("cannot create directory link in this environment")
        inventory = scan(LibraryStorage(self.root), None, recursive=True)
        self.assertEqual([item["path"] for item in inventory["archive"]],
                         ["A.pdf"])
        self.assertTrue(any(item["path"] == "linked"
                            for item in inventory["skipped"]))


class InPlaceImportTest(TempLibraryTest):
    """In-place registration keeps all original bytes, paths and timestamps."""

    def test_new_library_from_root_and_nested_pdfs(self):
        self.place("A.pdf", pdf(b"A"))
        self.place("资料/2025/B.pdf", pdf(b"B"))
        before = self.originals()
        lib = self.library()
        path, results = lib.plan_import()
        self.assertEqual([item["action"] for item in results], ["add", "add"])
        self.assertTrue(all(item["title_provisional"] for item in results))
        self.assertFalse((self.root / CATALOG).exists())
        self.assertFalse((self.root / "01_未分类").exists())
        result = lib.apply(path)
        self.assertEqual(result["revision"], 1)
        self.assertEqual(len(lib.data["papers"]), 2)
        self.assertEqual({p["reading_status"] for p in lib.data["papers"]},
                         {"unknown"})
        self.assertEqual({p["files"][0]["path"] for p in lib.data["papers"]},
                         {"A.pdf", "资料/2025/B.pdf"})
        self.assertEqual(before, self.originals())
        self.assertTrue((self.root / "01_未分类").is_dir())
        self.assertTrue((self.root / INBOX).is_dir())
        self.assertTrue((self.root / "README.md").is_file())
        page = (self.root / "index.html").read_text(encoding="utf-8")
        self.assertIn("资料/2025/B.pdf", page)
        self.assertEqual(lib.apply(path)["state"], "already_applied")
        self.assertEqual(len(lib.data["papers"]), 2)

    def test_existing_library_adds_only_new_file_and_is_idempotent(self):
        self.place("A.pdf", pdf(b"A"))
        self.place("资料/2025/B.pdf", pdf(b"B"))
        before = self.originals()
        lib = self.library()
        path, results = lib.plan_import()
        lib.apply(path)
        ids = {p["files"][0]["path"]: p["id"] for p in lib.data["papers"]}
        chosen = next(p for p in lib.data["papers"] if p["title"] == "A")
        lib.apply(lib.plan_status([{"paper_id": chosen["id"],
                                    "expected_status": "unknown",
                                    "status": "read",
                                    "rule": "用户指定"}])[0])
        link_plan, _ = lib.plan_links([{
            "paper_id": chosen["id"], "links": {"project": "https://example.org/p"},
            "evidence": "作者官方仓库"}])
        lib.apply(link_plan)
        revision = lib.data["revision"]
        self.place("资料/2025/C.pdf", pdf(b"C"))
        before_c = self.originals()
        plan, results = lib.plan_import()
        self.assertEqual([(r["source"], r["action"]) for r in results],
                         [("资料/2025/C.pdf", "add")])
        lib.apply(plan)
        self.assertEqual(lib.data["revision"], revision + 1)
        self.assertEqual(len(lib.data["papers"]), 3)
        self.assertEqual({p["files"][0]["path"]: p["id"]
                          for p in lib.data["papers"] if p["id"] in ids.values()}, ids)
        current = lib.get_paper(chosen["id"])
        self.assertEqual(current["reading_status"], "read")
        self.assertEqual(current["links"], {"project": "https://example.org/p"})
        again, results_again = lib.plan_import()
        self.assertEqual(results_again, [])
        self.assertEqual(lib.apply(again)["state"], "unchanged")
        self.assertEqual(lib.data["revision"], revision + 1)
        self.assertEqual(before_c, self.originals())
        after = self.originals()
        for key, value in before.items():
            self.assertEqual(after[key], value)

    def test_identical_content_skips_and_same_name_different_content_adds(self):
        self.place("one/A.pdf", pdf(b"same"))
        self.place("two/copy.pdf", pdf(b"same"))
        self.place("three/A.pdf", pdf(b"different"))
        lib = self.library()
        path, results = lib.plan_import()
        by_source = {item["source"]: item for item in results}
        self.assertEqual(by_source["one/A.pdf"]["action"], "add")
        self.assertEqual(by_source["three/A.pdf"]["action"], "add")
        self.assertEqual(by_source["two/copy.pdf"]["action"], "skip")
        self.assertIn(by_source["two/copy.pdf"]["existing"],
                      {"one/A.pdf", "three/A.pdf"})
        self.assertEqual(sorted(item["action"] for item in results),
                         ["add", "add", "skip"])
        lib.apply(path)
        self.assertEqual(len(lib.data["papers"]), 2)
        self.assertEqual(sorted(p["title"] for p in lib.data["papers"]),
                         ["A", "A"])
        self.assertEqual(len({p["id"] for p in lib.data["papers"]}), 2)
        hashes = {p["files"][0]["sha256"] for p in lib.data["papers"]}
        self.assertEqual(len(hashes), 2)

    def test_later_copy_matches_registered_content_without_new_record(self):
        self.place("A.pdf", pdf(b"same"))
        lib = self.library()
        path, _ = lib.plan_import()
        lib.apply(path)
        revision = lib.data["revision"]
        raw = lib.raw
        copy = self.place("资料/copy-of-A.pdf", pdf(b"same"))
        before = (copy.read_bytes(), copy.stat().st_mtime_ns)
        plan, results = lib.plan_import()
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["action"], "skip")
        self.assertEqual(results[0]["existing"], "A.pdf")
        self.assertEqual(lib.apply(plan)["state"], "unchanged")
        self.assertEqual(lib.raw, raw)
        self.assertEqual(lib.data["revision"], revision)
        self.assertEqual(before, (copy.read_bytes(), copy.stat().st_mtime_ns))

    def test_choices_override_and_custom_collection(self):
        self.place("资料/one.pdf", pdf(b"one"))
        self.place("root.pdf", pdf(b"root"))
        choices = {
            "collections": [{"key": "11", "folder": "11_示例主题"}],
            "papers": [{
                "source": "资料/one.pdf", "collection": "11",
                "title": "有依据的题名", "tags": ["示例标签"],
                "evidence": "PDF 首页及用户指定",
            }],
        }
        original = self.originals()
        lib = self.library()
        path, results = lib.plan_import(choices)
        by_source = {item["source"]: item for item in results}
        self.assertFalse(by_source["资料/one.pdf"]["title_provisional"])
        self.assertEqual(by_source["资料/one.pdf"]["collection"], "11")
        self.assertTrue(by_source["root.pdf"]["title_provisional"])
        self.assertEqual(by_source["root.pdf"]["collection"], "01")
        lib.apply(path)
        chosen = next(p for p in lib.data["papers"] if p["title"] == "有依据的题名")
        self.assertEqual(chosen["tags"], ["示例标签"])
        self.assertEqual(chosen["collection"], "11")
        self.assertEqual(chosen["files"][0]["path"], "资料/one.pdf")
        self.assertTrue((self.root / "11_示例主题").is_dir())
        self.assertTrue((self.root / "01_未分类").is_dir())
        self.assertEqual(original, self.originals())

    def test_unknown_collection_and_bad_choices_are_rejected(self):
        self.place("A.pdf", pdf(b"A"))
        lib = self.library()
        invalid = [
            {"papers": [{"source": "A.pdf", "collection": "99",
                         "evidence": "用户说属于未知分类"}]},
            {"collections": [{"key": "01", "folder": "01_a"}],
             "papers": [{"source": "A.pdf", "title": "无依据"}]},
            {"collections": [{"key": "1", "folder": "01_bad"}]},
            {"papers": [{"source": "../A.pdf", "title": "bad",
                         "evidence": "越界"}]},
            {"unexpected": []},
        ]
        for choices in invalid:
            with self.subTest(choices=choices), self.assertRaises(ValueError):
                lib.plan_import(choices)
        self.assertFalse((self.root / CATALOG).exists())

    def test_choice_for_registered_or_absent_file_is_review_only(self):
        self.place("A.pdf", pdf(b"A"))
        lib = self.library()
        path, _ = lib.plan_import()
        lib.apply(path)
        revision = lib.data["revision"]
        choices = {"papers": [
            {"source": "A.pdf", "title": "后来改题", "evidence": "不能覆盖"},
            {"source": "missing.pdf", "title": "不存在", "evidence": "不在清单"},
        ]}
        plan, results = lib.plan_import(choices)
        self.assertEqual([item["action"] for item in results],
                         ["review", "review"])
        self.assertIn("不改动已有字段", results[0]["reason"])
        self.assertEqual(lib.apply(plan)["state"], "unchanged")
        self.assertEqual(lib.data["revision"], revision)
        self.assertEqual(lib.data["papers"][0]["title"], "A")

    def test_existing_library_and_legacy_library_are_reused(self):
        self.place("A.pdf", pdf(b"A"))
        lib = self.library()
        lib.initialize_at()
        first_id = lib.data["papers"][0]["id"]
        raw = lib.raw
        reused = self.library().initialize_at()
        self.assertEqual(reused["state"], "existing")
        self.assertIn("plan-import", reused["hint"])
        self.assertEqual(self.library().raw, raw)
        self.assertEqual(self.library().data["papers"][0]["id"], first_id)

    def test_explicit_init_accepts_empty_directory(self):
        lib = self.library()
        result = lib.initialize_at()
        self.assertEqual(result["revision"], 1)
        self.assertEqual(lib.data["papers"], [])
        self.assertEqual(lib.data["collections"], {"01": "01_未分类"})
        self.assertTrue((self.root / INBOX).is_dir())
        self.assertTrue((self.root / "01_未分类").is_dir())
        self.assertTrue((self.root / "README.md").is_file())
        self.assertTrue((self.root / "index.html").is_file())

    def test_init_explicit_legacy_readme_redirects_without_writes(self):
        self.place("10_主题/A.pdf", pdf(b"A"))
        self.place("README.md", "- [A](<10_主题/A.pdf>) — 说明\n")
        lib = self.library()
        with self.assertRaisesRegex(ValueError, "migrate"):
            lib.initialize_at()
        with self.assertRaisesRegex(ValueError, "migrate"):
            lib.plan_import()
        self.assertFalse((self.root / CATALOG).exists())
        self.assertFalse((self.root / INBOX).exists())

    def test_existing_user_readme_untouched(self):
        self.place("10_主题/A.pdf", pdf(b"A"))
        readme = self.place("README.md", "# 我的说明\n\n请勿改写。\n")
        lib = self.library()
        lib.initialize_at()
        self.assertEqual(readme.read_bytes(), "# 我的说明\n\n请勿改写。\n".encode())

    def test_directory_creation_recovers_before_catalog_commit(self):
        self.place("资料/A.pdf", pdf(b"A"))
        lib = self.library()
        plan, _ = lib.plan_import()
        calls = []

        def fail_catalog(relative, data):
            calls.append(relative)
            raise OSError("simulated interruption before catalog")

        with mock.patch.object(lib.storage, "write_json", side_effect=fail_catalog):
            with self.assertRaises(OSError):
                lib.apply(plan)
        self.assertEqual(calls, [CATALOG])
        self.assertTrue((self.root / "01_未分类").is_dir())
        self.assertTrue((self.root / INBOX).is_dir())
        self.assertFalse((self.root / CATALOG).exists())
        restarted = self.library()
        result = restarted.apply()
        self.assertEqual(result["revision"], 1)
        self.assertEqual(len(restarted.data["papers"]), 1)
        self.assertTrue((self.root / "index.html").is_file())
        self.assertFalse(restarted.pending.exists())

    def test_normal_legacy_migration_is_not_redirected(self):
        self.place("10_主题/Bench.pdf", b"legacy")
        self.place("README.md",
                   "- [Bench](<10_主题/Bench.pdf>) — 说明\n")
        (self.root / INBOX).mkdir()
        lib = self.library()
        path, report = lib.migration_plan()
        self.assertIsNotNone(path)
        self.assertEqual(report["papers"], 1)


if __name__ == "__main__":
    unittest.main()
