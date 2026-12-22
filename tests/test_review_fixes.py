"""Regression coverage for REVIEW-1.5 program-side fixes."""

import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from paper_library import cli
from paper_library import importer as importer_module
from paper_library.inventory import check, scan
from paper_library.library import PaperLibrary
from paper_library.storage import CATALOG, INBOX, LibraryStorage, fingerprint


def pdf(label):
    return b"%PDF-1.4\n" + label.encode("ascii") + b"\n%%EOF\n"


class ReviewFixture(unittest.TestCase):
    """Build disposable libraries with isolated private state."""

    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.base = Path(workspace.name)
        env = mock.patch.dict(os.environ, PAPERS_HOME=str(self.base / "state"))
        env.start()
        self.addCleanup(env.stop)
        self.root = self.base / "papers"
        self.root.mkdir()

    def library(self, root=None):
        return PaperLibrary(LibraryStorage(root or self.root))

    def place(self, relative, content, root=None):
        path = (root or self.root) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            content = content.encode("utf-8")
        path.write_bytes(content)
        return path

    def add_read_linked_paper(self):
        self.place("A.pdf", pdf("A"))
        lib = self.library()
        lib.initialize_at()
        paper = lib.data["papers"][0]
        lib.update_status(paper["id"], "read")
        link_plan, _ = lib.plan_links([{
            "paper_id": paper["id"],
            "links": {"project": "https://example.org/official"},
            "evidence": "作者官方仓库",
        }])
        lib.apply(link_plan)
        return self.library(), paper["id"]


class MissingCatalogPageTest(ReviewFixture):
    """P1-1: an index without library.json is never a rebuild invitation."""

    def test_init_and_import_block_on_generated_page_without_catalog(self):
        lib, paper_id = self.add_read_linked_paper()
        before = lib.data
        raw = lib.raw
        page_bytes = (self.root / "index.html").read_bytes()
        self.assertIn(paper_id.encode(), page_bytes)
        (self.root / CATALOG).unlink()
        for action in ("initialize_at", "plan_import"):
            with self.subTest(action=action):
                with self.assertRaisesRegex(ValueError, "library.json"):
                    getattr(self.library(), action)()
                self.assertFalse((self.root / CATALOG).exists())
                self.assertEqual((self.root / "index.html").read_bytes(), page_bytes)
        (self.root / CATALOG).write_bytes(raw)
        restored = self.library()
        self.assertEqual(restored.data, before)
        restored.build()
        self.assertEqual(restored.data["papers"][0]["id"], paper_id)
        self.assertEqual(restored.data["papers"][0]["reading_status"], "read")
        self.assertEqual(
            restored.data["papers"][0]["links"]["project"],
            "https://example.org/official")
        page = (self.root / "index.html").read_text("utf-8")
        self.assertIn(paper_id, page)
        self.assertIn("https://example.org/official", page)
        self.assertEqual(check(restored.storage, restored.data)["issues"], [])

    def test_valid_legacy_library_missing_catalog_blocks_migrate_again(self):
        self.place("10_主题/A.pdf", pdf("A"))
        (self.root / INBOX).mkdir()
        self.place("README.md", "- [A](<10_主题/A.pdf>) — 合成旧条目\n")
        lib = self.library()
        plan, report = lib.migration_plan()
        self.assertIsNotNone(plan)
        self.assertEqual(report["papers"], 1)
        lib.apply(plan)
        paper = lib.data["papers"][0]
        lib.update_status(paper["id"], "read")
        link_plan, _ = lib.plan_links([{
            "paper_id": paper["id"], "links": {"project": "https://example.org/p"},
            "evidence": "官方项目"}])
        lib.apply(link_plan)
        raw = lib.raw
        page_bytes = (self.root / "index.html").read_bytes()
        (self.root / CATALOG).unlink()
        with self.assertRaisesRegex(ValueError, "library.json"):
            self.library().migration_plan()
        self.assertFalse((self.root / CATALOG).exists())
        self.assertEqual((self.root / "index.html").read_bytes(), page_bytes)
        (self.root / CATALOG).write_bytes(raw)
        restored = self.library()
        restored.build()
        self.assertEqual(restored.data["papers"][0]["id"], paper["id"])
        self.assertEqual(restored.data["papers"][0]["reading_status"], "read")
        self.assertEqual(restored.data["papers"][0]["links"]["project"],
                         "https://example.org/p")

    def test_page_created_after_preview_blocks_before_any_write(self):
        source = self.place("A.pdf", pdf("A"))
        original = (source.read_bytes(), source.stat().st_mtime_ns)
        lib = self.library()
        plan, _ = lib.plan_import()
        donor = self.base / "donor"
        self.place("A.pdf", pdf("A"), root=donor)
        donor_lib = self.library(donor)
        donor_lib.initialize_at()
        generated = (donor / "index.html").read_bytes()
        page = self.place("index.html", generated)
        with self.assertRaisesRegex(ValueError, "library.json"):
            lib.apply(plan)
        self.assertEqual(page.read_bytes(), generated)
        self.assertFalse((self.root / CATALOG).exists())
        self.assertFalse((self.root / "01_未分类").exists())
        self.assertEqual((source.read_bytes(), source.stat().st_mtime_ns), original)


class PreviewScopeTest(ReviewFixture):
    """P1-2: applying the original plan is stable when files arrive later."""

    def test_later_file_is_not_in_old_plan_and_preview_metadata_is_kept(self):
        self.place("A.pdf", pdf("A"))
        choices = {"papers": [{
            "source": "A.pdf", "title": "核对过的 A", "tags": ["已确认标签"],
            "evidence": "用户确认的合成信息",
        }]}
        lib = self.library()
        plan, results = lib.plan_import(choices)
        self.assertEqual(len(results), 1)
        planned = json.loads(Path(plan).read_bytes())["catalog"]["papers"]
        self.assertEqual(len(planned), 1)
        planned_a = planned[0]
        self.assertEqual(planned_a["tags"], ["已确认标签"])
        self.assertEqual(planned_a["title"], "核对过的 A")
        self.place("资料/2025/B.pdf", pdf("B"))
        self.assertEqual(lib.apply(plan)["revision"], 1)
        self.assertEqual(lib.data["papers"], [planned_a])
        unregistered = [item["path"] for item in
                        scan(lib.storage, lib.data, recursive=True)["archive"]
                        if not item["registered"]]
        self.assertEqual(unregistered, ["资料/2025/B.pdf"])
        next_plan, next_results = lib.plan_import()
        self.assertEqual([(item["source"], item["action"])
                          for item in next_results],
                         [("资料/2025/B.pdf", "add")])
        self.assertNotEqual(next_results[0]["id"], planned_a["id"])
        self.assertEqual(lib.apply(next_plan)["revision"], 2)
        self.assertEqual(lib.get_paper(planned_a["id"])["tags"], ["已确认标签"])


class ReadmeDetectionTest(ReviewFixture):
    """P1-3: ordinary or non-UTF-8 README files are preserved, not migrated."""

    def assert_ordinary_import(self, relative, readme_bytes, code):
        source = self.place(relative, pdf("A"))
        readme = self.place("README.md", readme_bytes)
        before = (source.read_bytes(), source.stat().st_mtime_ns)
        lib = self.library()
        result = lib.initialize_at()
        self.assertEqual(result["revision"], 1)
        self.assertEqual(len(lib.data["papers"]), 1)
        self.assertEqual(lib.data["papers"][0]["files"][0]["path"], relative)
        self.assertEqual(readme.read_bytes(), readme_bytes)
        self.assertEqual((source.read_bytes(), source.stat().st_mtime_ns), before)
        notice, = [item for item in result["notices"] if item["code"] == code]
        self.assertEqual(notice["path"], "README.md")
        self.assertIn("保留", notice["message"])
        self.assertIn("plan-import", notice["message"])

    def test_ordinary_root_pdf_link_is_not_legacy(self):
        self.assert_ordinary_import(
            "A.pdf", "- [Paper](A.pdf)\n".encode(), "readme_preserved")

    def test_ordinary_nested_pdf_link_is_not_legacy(self):
        self.assert_ordinary_import(
            "docs/A.pdf", "- [Paper](docs/A.pdf)\n".encode(),
            "readme_preserved")

    def test_non_utf8_readme_is_preserved_and_reported(self):
        self.assert_ordinary_import(
            "A.pdf", "- [Paper](A.pdf)\n中文说明\n".encode("gbk"),
            "readme_unreadable")

    def test_valid_legacy_readme_still_requires_migration(self):
        self.place("10_主题/A.pdf", pdf("A"))
        (self.root / INBOX).mkdir()
        old = "- [A](<10_主题/A.pdf>) — 合成旧条目\n".encode()
        readme = self.place("README.md", old)
        lib = self.library()
        with self.assertRaisesRegex(ValueError, "migrate"):
            lib.initialize_at()
        with self.assertRaisesRegex(ValueError, "migrate"):
            lib.plan_import()
        self.assertEqual(readme.read_bytes(), old)
        plan, report = lib.migration_plan()
        self.assertIsNotNone(plan)
        self.assertEqual(report["papers"], 1)
        lib.apply(plan)
        self.assertEqual(readme.read_bytes(), old)
        self.assertEqual(lib.data["papers"][0]["reading_status"], "unknown")

    def test_legacy_with_missing_file_still_requires_review(self):
        self.place("10_主题/A.pdf", pdf("A"))
        (self.root / INBOX).mkdir()
        old = ("- [A](<10_主题/A.pdf>) — 已有\n"
               "- [Ghost](<10_主题/Ghost.pdf>) — 缺失\n").encode()
        readme = self.place("README.md", old)
        lib = self.library()
        with self.assertRaisesRegex(ValueError, "migrate"):
            lib.initialize_at()
        plan, report = lib.migration_plan()
        self.assertIsNone(plan)
        self.assertEqual(report["missing"], ["10_主题/Ghost.pdf"])
        self.assertTrue(report["issues"])
        self.assertEqual(readme.read_bytes(), old)
        self.assertFalse((self.root / CATALOG).exists())


class IncompleteScanTest(ReviewFixture):
    """P1-4: partial installs disclose unreadable directories and retry path."""

    def test_init_reports_incomplete_then_incremental_import_adds_missing(self):
        self.place("good.pdf", pdf("good"))
        self.place("secret/a.pdf", pdf("secret"))
        storage = LibraryStorage(self.root)
        original = storage.list_files

        def restricted(folder=None):
            if folder == "secret":
                raise PermissionError("模拟拒绝访问 secret")
            return original(folder)

        with mock.patch.object(storage, "list_files", side_effect=restricted):
            lib = PaperLibrary(storage)
            result = lib.initialize_at()
        self.assertEqual(result["revision"], 1)
        self.assertEqual([p["files"][0]["path"] for p in lib.data["papers"]],
                         ["good.pdf"])
        failure, = result["incomplete"]
        self.assertEqual(failure["path"], "secret")
        self.assertIn("模拟拒绝访问 secret", failure["reason"])
        self.assertIn("恢复后重新运行", failure["retry"])
        self.assertTrue(any("secret" in item for item in result["issues"]))

        restarted = self.library()
        plan, results = restarted.plan_import()
        self.assertEqual([(item["source"], item["action"]) for item in results],
                         [("secret/a.pdf", "add")])
        planned = json.loads(Path(plan).read_bytes())
        self.assertFalse(planned.get("incomplete"))
        applied = restarted.apply(plan)
        self.assertNotIn("issues", applied)
        self.assertEqual(applied["revision"], 2)
        self.assertEqual({p["files"][0]["path"] for p in restarted.data["papers"]},
                         {"good.pdf", "secret/a.pdf"})

    def test_plan_import_and_cli_preview_expose_incomplete(self):
        self.place("good.pdf", pdf("good"))
        self.place("secret/a.pdf", pdf("secret"))
        original = LibraryStorage.list_files

        def restricted(storage, folder=None):
            if folder == "secret":
                raise PermissionError("nested unreadable")
            return original(storage, folder)

        args = cli.parser().parse_args(
            ["--root", str(self.root), "plan-import"])
        with mock.patch.object(LibraryStorage, "list_files", restricted):
            preview = cli.execute(args)
        self.assertEqual(len(preview["results"]), 1)
        self.assertEqual(preview["incomplete"][0]["path"], "secret")
        self.assertTrue(preview["issues"])
        plan = json.loads(Path(preview["plan"]).read_bytes())
        self.assertEqual(plan["incomplete"], preview["incomplete"])


class ReservedDirectoryTest(ReviewFixture):
    """P2: category targets cannot collide with library files."""

    def test_reserved_category_names_rejected_before_any_directory(self):
        self.place("A.pdf", pdf("A"))
        for folder in ("index.html", "Index.HTML", "library.json", "README.md",
                       "README.legacy.md", "library-old.json"):
            with self.subTest(folder=folder):
                choices = {
                    "collections": [{"key": "11", "folder": folder}],
                    "papers": [{"source": "A.pdf", "collection": "11",
                                "evidence": "测试保留名"}],
                }
                with self.assertRaisesRegex(ValueError, "保留"):
                    self.library().plan_import(choices)
                self.assertFalse(os.path.lexists(self.root / folder))
                self.assertFalse((self.root / CATALOG).exists())

    def test_commit_rechecks_reserved_directory_before_side_effects(self):
        self.place("A.pdf", pdf("A"))
        lib = self.library()
        plan, _ = lib.plan_import({
            "collections": [{"key": "11", "folder": "11_正常主题"}],
            "papers": [{"source": "A.pdf", "collection": "11",
                        "evidence": "正常预览"}],
        })
        data = json.loads(Path(plan).read_bytes())
        data["directories"] = ["Index.HTML"]
        with self.assertRaisesRegex(ValueError, "保留"):
            lib._preflight(data, False)
        self.assertFalse(os.path.lexists(self.root / "Index.HTML"))
        with self.assertRaisesRegex(ValueError, "保留"):
            lib._commit(data)
        self.assertFalse(os.path.lexists(self.root / "Index.HTML"))
        self.assertFalse((self.root / CATALOG).exists())


class DefaultClassificationTest(ReviewFixture):
    """P2: only direct top-level mappings are inferred; others are unclassified."""

    def test_numbered_directory_is_direct_but_root_file_is_unclassified(self):
        self.place("10_Math/ABC.pdf", pdf("ABC"))
        self.place("Other.pdf", pdf("Other"))
        lib = self.library()
        plan, _ = lib.plan_import()
        lib.apply(plan)
        by_path = {p["files"][0]["path"]: p for p in lib.data["papers"]}
        self.assertEqual(by_path["10_Math/ABC.pdf"]["collection"], "10")
        other = by_path["Other.pdf"]["collection"]
        self.assertNotEqual(other, "10")
        self.assertEqual(lib.data["collections"][other], "01_未分类")

    def test_existing_01_uses_next_available_number_for_unclassified(self):
        self.place("01_Math/ABC.pdf", pdf("ABC"))
        self.place("Other.pdf", pdf("Other"))
        lib = self.library()
        plan, _ = lib.plan_import()
        lib.apply(plan)
        by_path = {p["files"][0]["path"]: p for p in lib.data["papers"]}
        self.assertEqual(by_path["01_Math/ABC.pdf"]["collection"], "01")
        self.assertEqual(by_path["Other.pdf"]["collection"], "02")
        self.assertEqual(lib.data["collections"]["02"], "02_未分类")

    def test_existing_library_does_not_guess_unique_category(self):
        self.place("A.pdf", pdf("A"))
        lib = self.library()
        plan, _ = lib.plan_import({
            "collections": [{"key": "11", "folder": "11_显式主题"}],
            "papers": [{"source": "A.pdf", "collection": "11",
                        "evidence": "显式选择"}],
        })
        lib.apply(plan)
        self.assertEqual(lib.data["collections"], {"11": "11_显式主题"})
        self.place("New.pdf", pdf("New"))
        next_plan, results = lib.plan_import()
        self.assertEqual([item["action"] for item in results], ["add"])
        lib.apply(next_plan)
        new = next((p for p in lib.data["papers"] if p["title"] == "New"))
        self.assertNotEqual(new["collection"], "11")
        self.assertTrue(lib.data["collections"][new["collection"]].endswith("_未分类"))
        folder = lib.data["collections"][new["collection"]]
        self.assertTrue((self.root / folder).is_dir())


class OriginalHashTest(ReviewFixture):
    """P2: in-place adds are content-checked before commit."""

    def test_same_size_and_mtime_content_change_requires_new_preview(self):
        source = self.place("A.pdf", pdf("A"))
        original_stat = source.stat()
        lib = self.library()
        plan, _ = lib.plan_import()
        changed = pdf("B")
        self.assertEqual(len(changed), len(source.read_bytes()))
        source.write_bytes(changed)
        os.utime(source, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
        self.assertEqual(fingerprint(source)["mtime_ns"], original_stat.st_mtime_ns)
        planned_catalog = json.loads(Path(plan).read_bytes())["catalog"]
        self.assertEqual(planned_catalog["revision"], 1)
        with self.assertRaisesRegex(ValueError, "重新预览"):
            lib.apply(plan)
        self.assertFalse((self.root / CATALOG).exists())
        self.assertFalse((self.root / "01_未分类").exists())
        self.assertEqual(source.read_bytes(), changed)
        fresh_plan, _ = lib.plan_import()
        lib.apply(fresh_plan)
        expected = hashlib.sha256(changed).hexdigest()
        self.assertEqual(lib.data["papers"][0]["files"][0]["sha256"], expected)

    def test_apply_does_not_hash_unselected_existing_or_online_files(self):
        self.place("A.pdf", pdf("A"))
        self.place("B.pdf", pdf("B"))
        lib = self.library()
        plan, _ = lib.plan_import()
        lib.apply(plan)
        self.place("C.pdf", pdf("C"))
        next_plan, _ = lib.plan_import()
        original_hash = importer_module.file_hash
        calls = []

        def counted(path):
            calls.append(path.name)
            return original_hash(path)

        with mock.patch("paper_library.library.file_hash", side_effect=counted):
            lib.apply(next_plan)
        self.assertTrue(calls)
        self.assertEqual(set(calls), {"C.pdf"})


class CandidatePerformanceTest(ReviewFixture):
    """P2: new files only cause rechecks of existing files with the same size."""

    def test_unrelated_sizes_do_not_fingerprint_existing_files_again(self):
        for index in range(100):
            self.place(f"old/{index:03}.pdf", pdf("X" * (100 + index)))
        lib = self.library()
        plan, _ = lib.plan_import()
        lib.apply(plan)
        self.assertEqual(len(lib.data["papers"]), 100)
        for index in range(10):
            self.place(f"new/{index}.pdf", pdf("Y" * (300 + index)))
        real_fingerprint = importer_module.fingerprint
        calls = []

        def counted(path):
            calls.append(Path(path).name)
            return real_fingerprint(path)

        with mock.patch.object(importer_module, "fingerprint", side_effect=counted):
            plan, results = lib.plan_import()
        self.assertEqual([item["action"] for item in results], ["add"] * 10)
        self.assertEqual(len(calls), 20)
        self.assertEqual(set(calls), {f"{index}.pdf" for index in range(10)})
        self.assertEqual(lib.apply(plan)["revision"], 2)


if __name__ == "__main__":
    unittest.main()
