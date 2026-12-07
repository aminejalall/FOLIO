"""
Edge-case tests for scanning, analysis and proposals (nothing moves here).

    python -m unittest discover -s tests -v
"""

import getpass
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import analyzer   # noqa: E402
import organizer  # noqa: E402
import safety     # noqa: E402
import scanner    # noqa: E402

TEST_ROOT = Path.home() / "FOLIO_Sample" / "_tests"


class ScanSafetyTests(unittest.TestCase):

    def setUp(self):
        self.base = TEST_ROOT / self._testMethodName
        shutil.rmtree(self.base, ignore_errors=True)
        self.root = self.base / "Folder"
        self.root.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.base, ignore_errors=True)

    def write(self, rel, data="x"):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        return path

    def files(self, analysis):
        return {f["name"]: f for f in analysis.files}

    # --- Which folders may be scanned ---------------------------------------

    def test_protected_and_invalid_folders_are_refused(self):
        refused = ["", "relative\\path", "C:\\", str(Path.home()), os.environ["SystemRoot"],
                   os.environ["ProgramFiles"], str(safety.APP_DIR), str(safety.APP_DATA_DIR.parent),
                   str(self.base / "does-not-exist"), str(self.write("a-file.txt"))]
        for path in refused:
            with self.subTest(path=path), self.assertRaises(safety.UnsafePathError):
                safety.validate_root(path)

    def test_a_normal_folder_is_accepted(self):
        self.assertEqual(safety.validate_root(f'  "{self.root}"  '), self.root.resolve())

    # --- Scanning -------------------------------------------------------------

    def test_junction_to_outside_is_not_followed(self):
        outside = self.base / "Outside"
        (outside / "secret.txt").parent.mkdir(parents=True)
        (outside / "secret.txt").write_text("must stay invisible")
        link = self.root / "link"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)
        try:
            result = scanner.scan(str(self.root))
            self.assertNotIn("secret.txt", [f.name for f in result.files])
            self.assertIn("junction", " ".join(s.reason for s in result.skipped))
        finally:
            os.rmdir(link)                                     # removes only the junction

    def test_inaccessible_folder_is_reported_and_scan_continues(self):
        self.write("visible.txt")
        locked = self.root / "Locked"
        (locked / "hidden.txt").parent.mkdir()
        (locked / "hidden.txt").write_text("cannot be listed")
        user = getpass.getuser()
        subprocess.run(["icacls", str(locked), "/deny", f"{user}:(RD)"], check=True, capture_output=True)
        try:
            result = scanner.scan(str(self.root))
            self.assertEqual([f.name for f in result.files], ["visible.txt"])
            self.assertTrue(any("Permission denied" in s.reason for s in result.skipped))
        finally:
            subprocess.run(["icacls", str(locked), "/remove:d", user], capture_output=True)

    def test_empty_folder(self):
        analysis = analyzer.analyze(scanner.scan(str(self.root)))
        self.assertEqual(analysis.stats["total_files"], 0)
        self.assertEqual(organizer.build_proposal(analysis).moves, [])

    # --- Analysis ---------------------------------------------------------------

    def test_unusual_names_and_extensions(self):
        self.write("été résumé (final).PDF")
        self.write("README")
        self.write("data.xyz123")
        self.write(".gitignore")
        files = self.files(analyzer.analyze(scanner.scan(str(self.root))))
        self.assertEqual(files["été résumé (final).PDF"]["category"], "Documents")   # upper-case extension
        self.assertEqual(files["README"]["category"], "Other")
        self.assertIn("No file extension", files["README"]["category_reason"])
        self.assertEqual(files["data.xyz123"]["category"], "Other")
        self.assertEqual(files[".gitignore"]["category"], "Other")

    def test_duplicates_need_identical_content_not_just_size(self):
        self.write("a.jpg", "same bytes")
        self.write("copy of a.jpg", "same bytes")
        self.write("sub/a again.jpg", "same bytes")
        self.write("b.jpg", "diff bytes")                      # same size, different content
        analysis = analyzer.analyze(scanner.scan(str(self.root)))
        self.assertEqual(len(analysis.duplicate_groups), 1)
        self.assertEqual(len(analysis.duplicate_groups[0]["paths"]), 3)

    def test_quick_precheck_never_fakes_a_duplicate(self):
        # Same size, same first and last 64 KB, different middle: the quick
        # fingerprint matches, so only the full SHA-256 can tell them apart.
        head, tail = b"H" * analyzer.QUICK_BYTES, b"T" * analyzer.QUICK_BYTES
        self.write("one.bin", head + b"A" * 1000 + tail)
        self.write("two.bin", head + b"B" * 1000 + tail)
        self.write("three.bin", head + b"A" * 1000 + tail)          # true copy of one.bin
        groups = analyzer.analyze(scanner.scan(str(self.root))).duplicate_groups
        self.assertEqual([sorted(Path(p).name for p in g["paths"]) for g in groups], [["one.bin", "three.bin"]])

    # --- Proposal rules -----------------------------------------------------------

    def test_system_files_and_saved_web_pages_stay(self):
        ini = self.write("desktop.ini", "[.ShellClassInfo]")
        subprocess.run(["attrib", "+h", "+s", str(ini)], check=True)
        self.write("article.html", "<html>")
        self.write("article_files/pic.png")
        self.write("single.html", "<html>")
        try:
            proposal = organizer.build_proposal(analyzer.analyze(scanner.scan(str(self.root))))
            moved = {m.name for m in proposal.moves}
            kept = {k.name for k in proposal.kept}
            self.assertEqual(moved, {"single.html"})
            self.assertEqual(kept, {"desktop.ini", "article.html"})
        finally:
            subprocess.run(["attrib", "-h", "-s", str(ini)], capture_output=True)

    def test_name_conflicts_ignore_letter_case(self):
        self.write("Images/PHOTO.JPG", "already there")
        self.write("photo.jpg", "loose")
        proposal = organizer.build_proposal(analyzer.analyze(scanner.scan(str(self.root))))
        self.assertEqual([m.new_name for m in proposal.moves], ["photo (2).jpg"])

    # --- Drag-and-drop -----------------------------------------------------------

    def test_dropped_folder_file_and_unknown(self):
        import app
        folder = self.root
        file = self.write("notes.txt")
        self.assertEqual(app.drop_payload([{"name": "Folder", "pywebviewFullPath": str(folder)}]),
                         {"path": str(folder), "kind": "folder", "name": "Folder", "count": 1})
        dropped_file = app.drop_payload([{"name": "notes.txt", "pywebviewFullPath": str(file)},
                                         {"name": "x", "pywebviewFullPath": str(folder)}])
        self.assertEqual((dropped_file["path"], dropped_file["kind"], dropped_file["count"]),
                         (str(folder), "file", 2))                     # a file means its folder
        self.assertIsNone(app.drop_payload([{"name": "from-a-browser"}])["path"])

    def test_a_file_named_like_a_category_blocks_that_folder(self):
        self.write("Images", "a file, not a folder")
        self.write("photo.jpg")
        proposal = organizer.build_proposal(analyzer.analyze(scanner.scan(str(self.root))))
        self.assertEqual([k.name for k in proposal.kept if k.name == "photo.jpg"], ["photo.jpg"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
