"""
Safety tests for moving files and undoing. Run from the project folder:

    python -m unittest discover -s tests -v

Every test builds a throwaway folder under ~/FOLIO_Sample/_tests, so your
real files are never involved. History records go to a separate test
folder too. The central check is `fingerprint()`: the SHA-256 of every file
in the tree. Comparing fingerprints before and after proves that no file
was lost, duplicated or modified.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import analyzer   # noqa: E402
import history    # noqa: E402
import organizer  # noqa: E402
import scanner    # noqa: E402

TEST_ROOT = Path.home() / "FOLIO_Sample" / "_tests"


def fingerprint(root: Path) -> dict:
    """{relative path: sha256} for every file under root."""
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in root.rglob("*") if p.is_file()}


def contents(root: Path) -> Counter:
    """The multiset of file contents, ignoring where they are."""
    return Counter(fingerprint(root).values())


def scan(root: Path):
    return analyzer.analyze(scanner.scan(str(root)))


class OrganizeUndoTests(unittest.TestCase):

    def setUp(self):
        self.base = TEST_ROOT / self._testMethodName
        if self.base.exists():
            shutil.rmtree(self.base)
        self.root = self.base / "Messy"
        self.root.mkdir(parents=True)
        # Keep test history apart from the real one.
        self.history_patch = mock.patch.object(history, "OPS_DIR", self.base / "_history")
        self.history_patch.start()

        self.write("report.pdf", "loose report")
        self.write("photo.jpg", "loose photo")
        self.write("song.mp3", "loose song")
        self.write("setup.exe", "loose installer")
        self.write("été résumé (final).PDF", "unicode name")
        self.write("README", "no extension")
        self.write("Documents/report.pdf", "an OLDER report already here")   # name collision
        self.write("Projects/site/index.html", "organized subfolder")
        ini = self.write("desktop.ini", "[.ShellClassInfo]")
        subprocess.run(["attrib", "+h", "+s", str(ini)], check=True)

    def tearDown(self):
        self.history_patch.stop()
        subprocess.run(["attrib", "-h", "-s", str(self.root / "desktop.ini")], capture_output=True)
        shutil.rmtree(self.base, ignore_errors=True)

    def write(self, rel: str, text: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    # --- Execute ---------------------------------------------------------------

    def test_execute_moves_without_losing_or_overwriting(self):
        before = contents(self.root)
        result = organizer.execute(scan(self.root))

        self.assertEqual(result["operation"]["status"], history.COMPLETED)
        self.assertEqual(contents(self.root), before, "a file was lost, duplicated or changed")
        # The existing Documents/report.pdf is untouched; ours was renamed.
        self.assertEqual((self.root / "Documents/report.pdf").read_text(encoding="utf-8"), "an OLDER report already here")
        self.assertEqual((self.root / "Documents/report (2).pdf").read_text(encoding="utf-8"), "loose report")
        # Only the system file stays loose; subfolders are untouched.
        loose = [p.name for p in self.root.iterdir() if p.is_file()]
        self.assertEqual(loose, ["desktop.ini"])
        self.assertTrue((self.root / "Projects/site/index.html").exists())

    def test_plan_is_written_before_and_journal_after(self):
        organizer.execute(scan(self.root))
        op = history.load(history.list_operations()[0]["id"])
        moves = op.plan["moves"]
        moved = [e for e in op.journal() if e.get("event") == "moved"]
        self.assertEqual(len(moves), 6)
        self.assertEqual(len(moved), 6)
        self.assertEqual(op.meta["moved"], 6)

    def test_destination_taken_after_preview_is_not_overwritten(self):
        analysis = scan(self.root)                      # preview happens here
        self.write("Images/photo.jpg", "appeared after the preview")
        organizer.execute(analysis)
        self.assertEqual((self.root / "Images/photo.jpg").read_text(encoding="utf-8"), "appeared after the preview")
        self.assertEqual((self.root / "Images/photo (2).jpg").read_text(encoding="utf-8"), "loose photo")

    def test_locked_file_is_reported_and_others_continue(self):
        before = contents(self.root)
        with open(self.root / "song.mp3", "rb"):        # an open file can't be moved on Windows
            result = organizer.execute(scan(self.root))
        self.assertEqual(result["operation"]["status"], history.COMPLETED_WITH_ERRORS)
        self.assertEqual([f["name"] for f in result["failures"]], ["song.mp3"])
        self.assertTrue((self.root / "song.mp3").exists())
        self.assertEqual(contents(self.root), before)

    def test_excluded_files_and_categories_stay(self):
        analysis = scan(self.root)
        organizer.execute(analysis, excluded_paths=[str(self.root / "setup.exe")], excluded_categories=["Images"])
        self.assertTrue((self.root / "setup.exe").exists())
        self.assertTrue((self.root / "photo.jpg").exists())
        self.assertFalse((self.root / "Images").exists())

    def test_folder_with_user_files_is_never_removed_by_undo(self):
        op_id = organizer.execute(scan(self.root))["operation"]["id"]
        self.write("Images/added later by the user.png", "user file")
        organizer.undo(op_id)
        self.assertTrue((self.root / "Images/added later by the user.png").exists())

    def test_nothing_to_organize(self):
        empty = self.base / "Empty"
        empty.mkdir()
        with self.assertRaises(ValueError):
            organizer.execute(scan(empty))

    # --- Undo ------------------------------------------------------------------

    def test_undo_restores_the_exact_original_tree(self):
        before = fingerprint(self.root)
        op_id = organizer.execute(scan(self.root))["operation"]["id"]
        result = organizer.undo(op_id)
        self.assertEqual(result["operation"]["status"], history.UNDONE)
        self.assertEqual(fingerprint(self.root), before, "undo did not restore the original tree")
        self.assertFalse((self.root / "Images").exists(), "empty folder created by FOLIO should be removed")
        self.assertTrue((self.root / "Documents").exists(), "a folder that existed before must stay")

    def test_undo_twice_is_refused(self):
        op_id = organizer.execute(scan(self.root))["operation"]["id"]
        organizer.undo(op_id)
        with self.assertRaises(ValueError):
            organizer.undo(op_id)

    def test_undo_conflict_keeps_both_files(self):
        op_id = organizer.execute(scan(self.root))["operation"]["id"]
        self.write("photo.jpg", "a NEW file with the same name")
        result = organizer.undo(op_id)
        self.assertEqual((self.root / "photo.jpg").read_text(encoding="utf-8"), "a NEW file with the same name")
        self.assertEqual((self.root / "photo (restored).jpg").read_text(encoding="utf-8"), "loose photo")
        self.assertEqual(result["renamed"], [{"name": "photo.jpg", "restored_as": "photo (restored).jpg"}])

    def test_undo_reports_a_file_the_user_moved_then_retries(self):
        op_id = organizer.execute(scan(self.root))["operation"]["id"]
        hidden_away = self.root / "Projects" / "photo.jpg"
        os.rename(self.root / "Images/photo.jpg", hidden_away)     # the user moved it themselves

        first = organizer.undo(op_id)
        self.assertEqual(first["operation"]["status"], history.PARTIALLY_UNDONE)
        self.assertEqual([p["name"] for p in first["problems"]], ["photo.jpg"])
        self.assertTrue((self.root / "report.pdf").exists(), "the other files must still be restored")
        self.assertFalse((self.root / "Images").exists(), "FOLIO's folder was left empty, so it is removed")
        self.assertTrue(hidden_away.exists(), "the file the user moved is left alone")

        (self.root / "Images").mkdir()                              # user puts it back
        os.rename(hidden_away, self.root / "Images/photo.jpg")
        second = organizer.undo(op_id)
        self.assertEqual(second["operation"]["status"], history.UNDONE)
        self.assertTrue((self.root / "photo.jpg").exists())

    # --- Forgetting history ----------------------------------------------------

    def test_deleting_a_record_never_touches_the_files(self):
        op_id = organizer.execute(scan(self.root))["operation"]["id"]
        organized = fingerprint(self.root)
        history.delete(op_id)
        self.assertEqual(history.list_operations(), [])
        self.assertEqual(fingerprint(self.root), organized, "deleting history moved or removed files")
        with self.assertRaises(LookupError):
            organizer.undo(op_id)                           # it's forgotten: no undo anymore

    def test_delete_refuses_bad_ids_and_running_operations(self):
        for bad in ["", "..", "..\\..", "x/../../etc", "does-not-exist"]:
            with self.subTest(bad=bad), self.assertRaises(LookupError):
                history.delete(bad)
        op = history.start_operation(str(self.root), [], [])        # stays "running"
        with self.assertRaises(ValueError):
            history.delete(op.id)

    def test_clear_removes_finished_records_only(self):
        organizer.execute(scan(self.root))
        running = history.start_operation(str(self.root), [], [])
        self.assertEqual(history.clear(), 1)
        self.assertEqual([m["id"] for m in history.list_operations()], [running.id])

    # --- Crashes ---------------------------------------------------------------

    def test_crash_midway_is_marked_interrupted_and_undoable(self):
        before = fingerprint(self.root)
        real_rename, calls = os.rename, {"n": 0}

        def crashing_rename(src, dst):
            calls["n"] += 1
            if calls["n"] == 3:
                raise SystemExit("simulated crash")          # not an OSError: nothing catches it
            real_rename(src, dst)

        with mock.patch.object(organizer.os, "rename", crashing_rename):
            with self.assertRaises(SystemExit):
                organizer.execute(scan(self.root))

        self.assertEqual(history.list_operations()[0]["status"], history.RUNNING)
        self.assertEqual(history.recover_interrupted(), 1)
        meta = history.list_operations()[0]
        self.assertEqual(meta["status"], history.INTERRUPTED)

        organizer.undo(meta["id"])
        self.assertEqual(fingerprint(self.root), before)

    def test_crash_between_move_and_journal_is_recovered_from_disk(self):
        before = fingerprint(self.root)
        real_log = history.Operation.log

        def crashing_log(op, entry):
            if entry.get("event") == "moved" and entry["i"] == 1:
                raise SystemExit("crash right after the rename")   # file moved, line never written
            real_log(op, entry)

        with mock.patch.object(history.Operation, "log", crashing_log):
            with self.assertRaises(SystemExit):
                organizer.execute(scan(self.root))

        history.recover_interrupted()
        organizer.undo(history.list_operations()[0]["id"])
        self.assertEqual(fingerprint(self.root), before, "the unjournaled move was not recovered")


if __name__ == "__main__":
    unittest.main(verbosity=2)
