"""Regression coverage for REVIEW-1.5-R3 targeted fixes."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from paper_library import library as library_module
from paper_library.inventory import check
from paper_library.library import PaperLibrary
from paper_library.storage import INBOX, LibraryStorage


def pdf(label):
    return b"%PDF-1.4\n" + label.encode("ascii") + b"\n%%EOF\n"


class R3Fixture(unittest.TestCase):
    """Use only disposable libraries and isolated private state."""

    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.base = Path(workspace.name)
        env = mock.patch.dict(os.environ, PAPERS_HOME=str(self.base / "state"))
        env.start()
        self.addCleanup(env.stop)

    def place(self, root, relative, content):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, str):
            content = content.encode("utf-8")
        path.write_bytes(content)
        return path

    def library(self, root):
        return PaperLibrary(LibraryStorage(root))

    def make_case(self, name, existing):
        root = self.base / name
        root.mkdir()
        if existing:
            self.place(root, "A.pdf", pdf("A"))
            lib = self.library(root)
            lib.initialize_at()
            return root, lib, lib.data["papers"][0]["id"]
        return root, self.library(root), None

    def rename_after_pending(self, source, target):
        real_write = library_module.atomic_write
        renamed = []

        def wrapped(path, raw):
            real_write(path, raw)
            if Path(path).name == "pending.json" and not renamed:
                source.rename(target)
                renamed.append(True)

        return mock.patch.object(library_module, "atomic_write", wrapped), renamed

    def interrupt_after_pending(self):
        real_write = library_module.atomic_write
        interrupted = []

        def wrapped(path, raw):
            real_write(path, raw)
            if Path(path).name == "pending.json" and not interrupted:
                interrupted.append(True)
                raise OSError("simulated process interruption")

        return mock.patch.object(library_module, "atomic_write", wrapped), interrupted

    def assert_original_library_safe(self, root, lib, existing, before_raw,
                                     before_page, source, target, renamed):
        self.assertEqual(renamed, [True])
        self.assertFalse(source.exists())
        self.assertEqual(target.read_bytes(), pdf("New"))
        self.assertFalse(lib.pending.exists())
        diagnostics = list(lib.storage.work.glob("*.invalidated.json"))
        self.assertEqual(len(diagnostics), 1)
        record = json.loads(diagnostics[0].read_bytes())
        self.assertEqual(record["state"], "invalidated")
        self.assertIn("New.pdf", record["reason"])
        self.assertIn("重新预览", record["reason"])
        if existing:
            self.assertEqual((root / "library.json").read_bytes(), before_raw)
            self.assertEqual((root / "index.html").read_bytes(), before_page)
        else:
            self.assertFalse((root / "library.json").exists())
            self.assertFalse((root / "index.html").exists())
            self.assertFalse((root / "01_未分类").exists())
            self.assertFalse((root / INBOX).exists())


class MovedSourcePendingTest(R3Fixture):
    """P1: a missing in-place source invalidates only the safe no-effect plan."""

    def test_first_commit_rename_new_and_existing(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                root, lib, old_id = self.make_case(
                    f"first-{existing}", existing)
                before_raw, before_page = lib.raw, None
                if existing:
                    before_page = (root / "index.html").read_bytes()
                source = self.place(root, "New.pdf", pdf("New"))
                target = root / "Moved.pdf"
                plan, _ = lib.plan_import()
                patch, renamed = self.rename_after_pending(source, target)
                with patch, self.assertRaisesRegex(ValueError, "安全作废"):
                    lib.apply(plan)
                self.assert_original_library_safe(
                    root, lib, existing, before_raw, before_page,
                    source, target, renamed)
                if existing:
                    self.assertEqual(lib.update_status(old_id, "read")["revision"], 2)
                fresh, results = lib.plan_import()
                self.assertEqual([(item["source"], item["action"])
                                  for item in results], [("Moved.pdf", "add")])
                expected = 3 if existing else 1
                self.assertEqual(lib.apply(fresh)["revision"], expected)
                moved = next(p for p in lib.data["papers"]
                             if p["files"][0]["path"] == "Moved.pdf")
                self.assertEqual(lib.update_status(
                    moved["id"], "read")["revision"], expected + 1)
                self.assertEqual(lib.get_paper(moved["id"])["reading_status"], "read")
                if existing:
                    self.assertEqual(lib.get_paper(old_id)["reading_status"], "read")

    def test_interrupted_pending_rename_then_recover_new_and_existing(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                root, lib, old_id = self.make_case(
                    f"recover-{existing}", existing)
                before_raw = lib.raw
                before_page = ((root / "index.html").read_bytes()
                               if existing else None)
                source = self.place(root, "New.pdf", pdf("New"))
                target = root / "Moved.pdf"
                plan, _ = lib.plan_import()
                patch, interrupted = self.interrupt_after_pending()
                with patch, self.assertRaisesRegex(OSError, "simulated"):
                    lib.apply(plan)
                self.assertEqual(interrupted, [True])
                self.assertTrue(lib.pending.exists())
                self.assertTrue(source.exists())
                source.rename(target)
                with self.assertRaisesRegex(ValueError, "安全作废"):
                    lib.apply()
                self.assertFalse(lib.pending.exists())
                record, = list(lib.storage.work.glob("*.invalidated.json"))
                diagnostic = json.loads(record.read_bytes())
                self.assertEqual(diagnostic["state"], "invalidated")
                self.assertIn("New.pdf", diagnostic["reason"])
                self.assertIn("重新预览", diagnostic["reason"])
                if existing:
                    self.assertEqual((root / "library.json").read_bytes(), before_raw)
                    self.assertEqual((root / "index.html").read_bytes(), before_page)
                    self.assertEqual(lib.update_status(old_id, "read")["revision"], 2)
                else:
                    self.assertFalse((root / "library.json").exists())
                    self.assertFalse((root / "index.html").exists())
                fresh, results = lib.plan_import()
                self.assertEqual(results[0]["source"], "Moved.pdf")
                expected = 3 if existing else 1
                self.assertEqual(lib.apply(fresh)["revision"], expected)
                self.assertEqual(check(lib.storage, lib.data)["issues"], [])

    def test_invalid_pending_retired_when_new_plan_is_submitted(self):
        for existing in (False, True):
            with self.subTest(existing=existing):
                root, lib, old_id = self.make_case(
                    f"new-plan-{existing}", existing)
                before_raw = lib.raw
                before_page = ((root / "index.html").read_bytes()
                               if existing else None)
                source = self.place(root, "New.pdf", pdf("New"))
                target = root / "Moved.pdf"
                old_plan, _ = lib.plan_import()
                patch, interrupted = self.interrupt_after_pending()
                with patch, self.assertRaisesRegex(OSError, "simulated"):
                    lib.apply(old_plan)
                self.assertEqual(interrupted, [True])
                source.rename(target)
                fresh, results = lib.plan_import()
                self.assertEqual([(item["source"], item["action"])
                                  for item in results], [("Moved.pdf", "add")])
                expected = 2 if existing else 1
                self.assertEqual(lib.apply(fresh)["revision"], expected)
                self.assertFalse(lib.pending.exists())
                old_key = library_module.digest(Path(old_plan).read_bytes())
                record = json.loads(
                    (lib.storage.work / f"{old_key}.invalidated.json").read_bytes())
                self.assertEqual(record["state"], "invalidated")
                self.assertIn("New.pdf", record["reason"])
                if existing:
                    self.assertNotEqual((root / "library.json").read_bytes(),
                                        before_raw)
                    self.assertNotEqual((root / "index.html").read_bytes(),
                                        before_page)
                moved = next(p for p in lib.data["papers"]
                             if p["files"][0]["path"] == "Moved.pdf")
                self.assertEqual(lib.update_status(
                    moved["id"], "read")["revision"], expected + 1)
                if existing:
                    self.assertEqual(lib.get_paper(old_id)["reading_status"],
                                     "unknown")

    def test_permission_error_keeps_pending_for_recovery(self):
        root, lib, _ = self.make_case("permission", True)
        source = self.place(root, "New.pdf", pdf("New"))
        plan, _ = lib.plan_import()
        real_write = library_module.atomic_write
        original_fingerprint = library_module.fingerprint
        denied = []

        def wrapped_write(path, raw):
            real_write(path, raw)
            if Path(path).name == "pending.json":
                denied.append(True)

        def restricted_fingerprint(path):
            if denied and path.name == "New.pdf":
                raise PermissionError("temporary access denied")
            return original_fingerprint(path)

        with mock.patch.object(library_module, "atomic_write", wrapped_write), \
                mock.patch.object(library_module, "fingerprint",
                                  restricted_fingerprint):
            with self.assertRaises(PermissionError):
                lib.apply(plan)
        self.assertEqual(denied, [True])
        self.assertTrue(lib.pending.exists())
        self.assertEqual(list(lib.storage.work.glob("*.invalidated.json")), [])
        # Once the transient denial disappears, the original recovery succeeds.
        self.assertEqual(lib.apply()["revision"], 2)
        self.assertFalse(lib.pending.exists())
        self.assertTrue(source.exists())


class MixedLegacyReadmeTest(R3Fixture):
    """P2: direct and explicitly referenced nested paths share one path group."""

    def mixed_root(self, include_nested=True):
        root = self.base / f"mixed-{include_nested}"
        (root / INBOX).mkdir(parents=True)
        a = self.place(root, "10_Papers/A.pdf", pdf("A"))
        nested = self.place(root, "10_Papers/2025/B.pdf", pdf("B"))
        readme = self.place(
            root, "README.md",
            "- [A](<10_Papers/A.pdf>) — 直属\n"
            "- [B](<10_Papers/2025/B.pdf>) — 嵌套\n")
        if not include_nested:
            nested.unlink()
        return root, a, nested, readme

    def test_mixed_direct_and_nested_preview_and_commit(self):
        root, _, nested, readme = self.mixed_root()
        original_readme = readme.read_bytes()
        lib = self.library(root)
        plan, report = lib.migration_plan()
        self.assertIsNotNone(plan)
        self.assertEqual(report["papers"], 2)
        self.assertEqual(report["files"], 2)
        self.assertEqual(report["missing"], [])
        self.assertEqual(report["unlisted"], [])
        self.assertEqual(report["issues"], [])
        self.assertFalse((root / "library.json").exists())
        applied = lib.apply(plan)
        self.assertEqual(applied["revision"], 1)
        self.assertEqual({p["files"][0]["path"] for p in lib.data["papers"]},
                         {"10_Papers/A.pdf", "10_Papers/2025/B.pdf"})
        self.assertEqual(lib.data["papers"][0]["reading_status"], "unknown")
        self.assertEqual(readme.read_bytes(), original_readme)
        self.assertEqual(nested.read_bytes(), pdf("B"))
        self.assertEqual(check(lib.storage, lib.data)["issues"], [])

    def test_mixed_with_missing_nested_reference_stops_preview(self):
        root, _, _, readme = self.mixed_root(include_nested=False)
        original_readme = readme.read_bytes()
        lib = self.library(root)
        plan, report = lib.migration_plan()
        self.assertIsNone(plan)
        self.assertEqual(report["missing"], ["10_Papers/2025/B.pdf"])
        self.assertEqual(report["unlisted"], [])
        self.assertTrue(report["issues"])
        self.assertEqual(readme.read_bytes(), original_readme)
        self.assertFalse((root / "library.json").exists())

    def test_nested_reference_disappears_after_preview_blocks_commit(self):
        root, a_file, nested, readme = self.mixed_root()
        original_readme = readme.read_bytes()
        lib = self.library(root)
        plan, report = lib.migration_plan()
        self.assertIsNotNone(plan)
        nested.unlink()
        with self.assertRaises((FileNotFoundError, ValueError)):
            lib.apply(plan)
        self.assertFalse((root / "library.json").exists())
        self.assertFalse((root / "index.html").exists())
        self.assertFalse(lib.pending.exists())
        self.assertEqual(readme.read_bytes(), original_readme)
        self.assertEqual(a_file.read_bytes(), pdf("A"))
        # Restoring the referenced nested file makes the preview usable again.
        self.place(root, "10_Papers/2025/B.pdf", pdf("B"))
        fresh, report = lib.migration_plan()
        self.assertIsNotNone(fresh)
        self.assertEqual(report["missing"], [])
        self.assertEqual(lib.apply(fresh)["revision"], 1)
        self.assertEqual(len(lib.data["papers"]), 2)


if __name__ == "__main__":
    unittest.main()
