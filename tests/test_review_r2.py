"""Regression coverage for REVIEW-1.5-R2 program-side fixes."""

import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from paper_library import importer as importer_module
from paper_library import library as library_module
from paper_library.inventory import check
from paper_library.library import PaperLibrary
from paper_library.storage import INBOX, LibraryStorage


def pdf(label):
    return b"%PDF-1.4\n" + label.encode("ascii") + b"\n%%EOF\n"


def embedded_catalog(html):
    """Read the JSON embedded in a generated disposable page."""
    marker = '<script type="application/json" id="catalog">'
    return json.loads(html.split(marker, 1)[1].split("</script>", 1)[0])


class R2Fixture(unittest.TestCase):
    """Create isolated libraries and private state for one review case."""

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

    def mutate_after_pending(self, source, replacement):
        """Let pending.json land, then change content without changing metadata."""
        real_write = library_module.atomic_write
        changed = []

        def wrapped(path, raw):
            real_write(path, raw)
            if Path(path).name == "pending.json" and not changed:
                stat = source.stat()
                source.write_bytes(replacement)
                os.utime(source, ns=(stat.st_atime_ns, stat.st_mtime_ns))
                changed.append(True)

        return mock.patch.object(library_module, "atomic_write", wrapped), changed


class StalePendingTest(R2Fixture):
    """P1-1: a failed in-place registration without side effects is safe to retire."""

    def test_new_library_retires_stale_pending_then_replans_status(self):
        source = self.place("New.pdf", pdf("New"))
        before = source.stat()
        lib = self.library()
        plan, results = lib.plan_import()
        self.assertEqual([item["action"] for item in results], ["add"])
        expected_old = json.loads(Path(plan).read_bytes())["catalog"][
            "papers"][0]["files"][0]["sha256"]
        replacement = pdf("Raw")
        self.assertEqual(len(replacement), len(source.read_bytes()))
        patch, changed = self.mutate_after_pending(source, replacement)
        with patch, self.assertRaisesRegex(ValueError, "安全作废"):
            lib.apply(plan)
        self.assertEqual(changed, [True])
        self.assertEqual(source.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertFalse(lib.pending.exists())
        self.assertFalse((self.root / "library.json").exists())
        self.assertFalse((self.root / "index.html").exists())
        self.assertFalse((self.root / "01_未分类").exists())
        self.assertFalse((self.root / INBOX).exists())
        diagnostics = list(lib.storage.work.glob("*.invalidated.json"))
        self.assertEqual(len(diagnostics), 1)
        record = json.loads(diagnostics[0].read_bytes())
        self.assertEqual(record["state"], "invalidated")
        self.assertEqual(record["plan"], str(plan))
        self.assertIn("重新预览", record["reason"])
        self.assertNotEqual(expected_old,
                            hashlib.sha256(replacement).hexdigest())
        fresh, fresh_results = lib.plan_import()
        self.assertEqual(fresh_results[0]["action"], "add")
        self.assertEqual(lib.apply(fresh)["revision"], 1)
        paper = lib.data["papers"][0]
        self.assertEqual(paper["files"][0]["sha256"],
                         hashlib.sha256(replacement).hexdigest())
        self.assertEqual(lib.update_status(paper["id"], "read")["revision"], 2)
        self.assertEqual(lib.data["papers"][0]["reading_status"], "read")

    def test_incremental_library_retires_then_replans_and_marks(self):
        self.place("A.pdf", pdf("A"))
        lib = self.library()
        lib.initialize_at()
        before_raw = lib.raw
        before_page = (self.root / "index.html").read_bytes()
        source = self.place("New.pdf", pdf("New"))
        stat = source.stat()
        plan, results = lib.plan_import()
        self.assertEqual([(item["source"], item["action"]) for item in results],
                         [("New.pdf", "add")])
        replacement = pdf("Raw")
        self.assertEqual(len(replacement), len(source.read_bytes()))
        patch, changed = self.mutate_after_pending(source, replacement)
        with patch, self.assertRaisesRegex(ValueError, "安全作废"):
            lib.apply(plan)
        self.assertEqual(changed, [True])
        self.assertEqual(source.stat().st_mtime_ns, stat.st_mtime_ns)
        self.assertFalse(lib.pending.exists())
        self.assertEqual((self.root / "library.json").read_bytes(), before_raw)
        self.assertEqual((self.root / "index.html").read_bytes(), before_page)
        status = check(lib.storage, lib.data)
        self.assertEqual(status["issues"], [])
        fresh, fresh_results = lib.plan_import()
        self.assertEqual(fresh_results[0]["source"], "New.pdf")
        self.assertEqual(lib.apply(fresh)["revision"], 2)
        paper = next(p for p in lib.data["papers"] if p["title"] == "New")
        self.assertEqual(lib.update_status(paper["id"], "read")["revision"], 3)
        self.assertEqual(lib.get_paper(paper["id"])["reading_status"], "read")

    def test_recover_reports_retired_plan_instead_of_looping(self):
        self.place("A.pdf", pdf("A"))
        lib = self.library()
        lib.initialize_at()
        source = self.place("New.pdf", pdf("New"))
        plan, _ = lib.plan_import()
        # Leave a real pending entry as the old program did, without side effects.
        task = {"plan": str(Path(plan).resolve()), "move": False,
                "replace_readme": False}
        lib.pending.parent.mkdir(parents=True, exist_ok=True)
        lib.pending.write_bytes(library_module.encode(task))
        source.write_bytes(pdf("Raw"))
        with self.assertRaisesRegex(ValueError, "安全作废"):
            lib.apply()
        self.assertFalse(lib.pending.exists())
        self.assertEqual(len(list(lib.storage.work.glob("*.invalidated.json"))), 1)
        fresh, _ = lib.plan_import()
        self.assertEqual(lib.apply(fresh)["revision"], 2)

    def test_new_plan_retires_old_safe_pending_and_commits(self):
        self.place("A.pdf", pdf("A"))
        lib = self.library()
        lib.initialize_at()
        source = self.place("New.pdf", pdf("New"))
        old_plan, _ = lib.plan_import()
        task = {"plan": str(Path(old_plan).resolve()), "move": False,
                "replace_readme": False}
        lib.pending.parent.mkdir(parents=True, exist_ok=True)
        lib.pending.write_bytes(library_module.encode(task))
        source.write_bytes(pdf("Raw"))
        fresh, results = lib.plan_import()
        self.assertNotEqual(Path(fresh), Path(old_plan))
        self.assertEqual(results[0]["action"], "add")
        outcome = lib.apply(fresh)
        self.assertEqual(outcome["revision"], 2)
        self.assertFalse(lib.pending.exists())
        old_key = library_module.digest(Path(old_plan).read_bytes())
        record = json.loads(
            (lib.storage.work / f"{old_key}.invalidated.json").read_bytes())
        self.assertEqual(record["plan"], str(Path(old_plan).resolve()))
        self.assertIn("New.pdf", record["reason"])
        self.assertEqual(lib.data["papers"][-1]["title"], "New")


class PageCatalogConflictTest(R2Fixture):
    """P1-2: newer or divergent same-revision pages are never overwritten."""

    def newer_page_fixture(self):
        self.place("A.pdf", pdf("A"))
        lib = self.library()
        lib.initialize_at()
        paper_id = lib.data["papers"][0]["id"]
        old_raw = lib.raw
        old_page = (self.root / "index.html").read_bytes()
        lib.update_status(paper_id, "read")
        new_raw = lib.raw
        new_page = (self.root / "index.html").read_bytes()
        self.assertEqual(embedded_catalog(new_page.decode())["revision"], 2)
        self.assertEqual(embedded_catalog(new_page.decode())["papers"][0]
                         ["reading_status"], "read")
        (self.root / "library.json").write_bytes(old_raw)
        return paper_id, old_raw, old_page, new_raw, new_page

    def test_newer_page_blocks_build_status_import_and_preserves_bytes(self):
        paper_id, old_raw, _, new_raw, new_page = self.newer_page_fixture()
        lib = self.library()
        self.assertEqual(lib.data["revision"], 1)
        self.assertEqual(lib.data["papers"][0]["reading_status"], "unknown")
        self.place("B.pdf", pdf("B"))
        operations = [
            ("build", lambda: lib.build(), "网页"),
            ("status", lambda: lib.update_status(paper_id, "reading"), "网页"),
            ("import", lambda: lib.plan_import(), "网页"),
        ]
        for name, operation, message in operations:
            with self.subTest(operation=name):
                with self.assertRaisesRegex(ValueError, message):
                    operation()
                self.assertEqual((self.root / "library.json").read_bytes(), old_raw)
                self.assertEqual((self.root / "index.html").read_bytes(), new_page)
                self.assertEqual(lib.data["revision"], 1)
        (self.root / "library.json").write_bytes(new_raw)
        restored = self.library()
        self.assertEqual(restored.build()["revision"], 2)
        payload = embedded_catalog((self.root / "index.html").read_text("utf-8"))
        self.assertEqual(payload["revision"], 2)
        self.assertEqual(payload["papers"][0]["reading_status"], "read")
        self.assertEqual(payload["papers"][0]["id"], paper_id)
        self.assertEqual(check(restored.storage, restored.data)["issues"], [])

    def test_older_page_is_rebuilt_from_newer_valid_catalog(self):
        _, _, old_page, new_raw, _ = self.newer_page_fixture()
        (self.root / "library.json").write_bytes(new_raw)
        lib = self.library()
        self.assertEqual(lib.data["revision"], 2)
        (self.root / "index.html").write_bytes(old_page)
        result = lib.build()
        self.assertEqual(result["revision"], 2)
        payload = embedded_catalog((self.root / "index.html").read_text("utf-8"))
        self.assertEqual(payload["revision"], 2)
        self.assertEqual(payload["papers"][0]["reading_status"], "read")

    def test_same_revision_divergence_blocks_but_timestamp_is_ignored(self):
        _, _, _, new_raw, new_page = self.newer_page_fixture()
        lib = self.library()
        (self.root / "library.json").write_bytes(new_raw)
        # A different generated time (and normal previews) does not make a page stale.
        normal = new_page.decode("utf-8")
        changed_time = re.sub(r'("generated": ")[^"]+"',
                              r'\g<1>2000-01-01T00:00+00:00"',
                              normal, count=1)
        self.assertNotEqual(changed_time, normal)
        (self.root / "index.html").write_text(changed_time, encoding="utf-8")
        self.assertEqual(lib.build()["revision"], 2)

        current_page = (self.root / "index.html").read_bytes()
        divergent = current_page.replace(b'"reading_status": "read"',
                                          b'"reading_status": "unread"', 1)
        self.assertNotEqual(divergent, current_page)
        (self.root / "index.html").write_bytes(divergent)
        for operation in (lib.build, lambda: lib.update_status(
                lib.data["papers"][0]["id"], "reading")):
            with self.subTest(operation=getattr(operation, "__name__", "status")):
                with self.assertRaisesRegex(ValueError, "不一致"):
                    operation()
                self.assertEqual((self.root / "library.json").read_bytes(), new_raw)
                self.assertEqual((self.root / "index.html").read_bytes(), divergent)


class NestedReadmeTest(R2Fixture):
    """P2: recognition matches the migrator's direct two-component paths."""

    def test_nested_link_under_numbered_directory_is_ordinary(self):
        self.place("10_Papers/2025/A.pdf", pdf("A"))
        readme = self.place(
            "README.md", "- [A](<10_Papers/2025/A.pdf>) — 普通说明\n")
        original = readme.read_bytes()
        lib = self.library()
        result = lib.initialize_at()
        self.assertEqual(result["revision"], 1)
        self.assertEqual(lib.data["papers"][0]["files"][0]["path"],
                         "10_Papers/2025/A.pdf")
        self.assertEqual(readme.read_bytes(), original)
        self.assertTrue(any(item["code"] == "readme_preserved"
                            for item in result["notices"]))

    def test_direct_legacy_with_missing_file_is_still_blocked(self):
        self.place("10_Papers/A.pdf", pdf("A"))
        self.place("README.md",
                   "- [A](<10_Papers/A.pdf>) — 已有\n"
                   "- [Missing](<10_Papers/Missing.pdf>) — 缺件\n")
        lib = self.library()
        with self.assertRaisesRegex(ValueError, "migrate"):
            lib.initialize_at()
        plan, report = lib.migration_plan()
        self.assertIsNone(plan)
        self.assertEqual(report["missing"], ["10_Papers/Missing.pdf"])


class ReturnedDiagnosticsTest(R2Fixture):
    """P2: diagnostics belong to the plan on every return path."""

    def test_unchanged_keeps_incomplete_and_recovery_clears_it(self):
        self.place("A.pdf", pdf("A"))
        lib = self.library()
        lib.initialize_at()
        before = lib.raw
        page = (self.root / "index.html").read_bytes()
        inbox = self.root / INBOX
        parked = self.base / "inbox-parked"
        inbox.rename(parked)
        plan, results = lib.plan_import()
        self.assertEqual(results, [])
        planned = json.loads(Path(plan).read_bytes())
        self.assertEqual(planned["incomplete"][0]["path"], INBOX)
        result = lib.apply(plan)
        self.assertEqual(result["state"], "unchanged")
        self.assertEqual(result["revision"], 1)
        self.assertEqual(result["incomplete"], planned["incomplete"])
        self.assertTrue(result["issues"])
        self.assertEqual(lib.raw, before)
        self.assertEqual((self.root / "index.html").read_bytes(), page)
        parked.rename(inbox)
        clean, _ = lib.plan_import()
        outcome = lib.apply(clean)
        self.assertEqual(outcome["state"], "unchanged")
        self.assertNotIn("incomplete", outcome)
        self.assertNotIn("issues", outcome)

    def test_first_and_replayed_apply_keep_incomplete_with_add(self):
        self.place("A.pdf", pdf("A"))
        lib = self.library()
        lib.initialize_at()
        inbox = self.root / INBOX
        parked = self.base / "inbox-parked"
        inbox.rename(parked)
        self.place("New.pdf", pdf("New"))
        plan, _ = lib.plan_import()
        planned = json.loads(Path(plan).read_bytes())
        self.assertEqual(planned["incomplete"][0]["path"], INBOX)
        first = lib.apply(plan)
        self.assertEqual(first["revision"], 2)
        self.assertEqual(first["incomplete"], planned["incomplete"])
        self.assertTrue(first["issues"])
        replayed = lib.apply(plan)
        self.assertEqual(replayed["state"], "already_applied")
        self.assertEqual(replayed["revision"], 2)
        self.assertEqual(replayed["incomplete"], planned["incomplete"])
        self.assertTrue(replayed["issues"])
        parked.rename(inbox)
        clean, _ = lib.plan_import()
        self.assertNotIn("incomplete", json.loads(Path(clean).read_bytes()))

    def test_notices_survive_already_applied(self):
        self.place("README.md", "# Ordinary notes\n\nNo legacy catalog.\n")
        lib = self.library()
        plan, results = lib.plan_import()
        self.assertEqual(results, [])
        planned = json.loads(Path(plan).read_bytes())
        self.assertEqual(planned["notices"][0]["code"], "readme_preserved")
        first = lib.apply(plan)
        self.assertEqual(first["notices"], planned["notices"])
        replay = lib.apply(plan)
        self.assertEqual(replay["state"], "already_applied")
        self.assertEqual(replay["notices"], planned["notices"])
        self.assertNotIn("issues", replay)


class DigestReadCountTest(R2Fixture):
    """P2: two files cost one preview digest and one final commit digest each."""

    def test_digest_counts_for_preview_and_apply(self):
        self.place("A.pdf", pdf("A"))
        self.place("B.pdf", pdf("B"))
        lib = self.library()
        preview_calls = []
        real_preview_hash = importer_module.file_hash

        def counted_preview(path):
            preview_calls.append(Path(path).name)
            return real_preview_hash(path)

        with mock.patch.object(importer_module, "file_hash",
                               side_effect=counted_preview):
            plan, results = lib.plan_import()
        self.assertEqual([item["action"] for item in results], ["add", "add"])
        self.assertEqual(sorted(preview_calls), ["A.pdf", "B.pdf"])
        apply_calls = []
        real_apply_hash = library_module.file_hash

        def counted_apply(path):
            apply_calls.append(Path(path).name)
            return real_apply_hash(path)

        with mock.patch.object(library_module, "file_hash",
                               side_effect=counted_apply):
            result = lib.apply(plan)
        self.assertEqual(result["revision"], 1)
        self.assertEqual(sorted(apply_calls), ["A.pdf", "B.pdf"])
        self.assertEqual(len(preview_calls) + len(apply_calls), 4)


if __name__ == "__main__":
    unittest.main()
