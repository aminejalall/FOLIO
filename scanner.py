"""
scanner.py — walks a folder and collects file metadata. READ-ONLY.

This module never opens, moves, renames or deletes anything. It only asks
Windows "what is in this folder?" and "how big / how old is this file?".

Try it from a terminal:
    python scanner.py "C:\\path\\to\\some\\folder"
"""

import os
import sys
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path

import safety


@dataclass
class FileRecord:
    """Everything FOLIO knows about one file after scanning."""
    name: str               # "invoice_2026.pdf"
    extension: str          # ".pdf" (lower-case, "" if none)
    size: int               # bytes
    modified: str           # ISO date, e.g. "2026-11-29T14:30:12"
    modified_ts: float      # same date as a number (easier to compare)
    path: str               # full path on disk
    relative_path: str      # path inside the selected folder
    is_loose: bool          # True = directly in the selected folder (can be organized)
    hidden_or_system: bool  # desktop.ini, Thumbs.db... never moved
    cloud_only: bool        # OneDrive online-only: content not on this disk


@dataclass
class Skipped:
    """Something the scanner chose not to enter or could not read."""
    path: str
    reason: str


@dataclass
class ScanResult:
    root: str
    files: list[FileRecord] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)
    folder_count: int = 0
    duration_seconds: float = 0.0

    def to_dict(self) -> dict:
        """Plain dict, ready to be sent to the frontend as JSON."""
        return asdict(self)


def scan(raw_path: str, on_progress=None) -> ScanResult:
    """Scan a folder and every subfolder beneath it.

    on_progress: optional function called as on_progress(files_found_so_far),
    so the interface can show a live counter.
    """
    root = safety.validate_root(raw_path)   # raises UnsafePathError if unsafe
    result = ScanResult(root=str(root))
    started = time.perf_counter()

    # Paths are handled as plain strings in this loop: it runs once per file,
    # and a folder can hold 100,000+ files. Every path we see is built by
    # os.scandir from the root's own text, so "the path inside the folder" is
    # simply the full path with the root's prefix cut off — no need for
    # pathlib's much slower relative_to().
    root_text = str(root)
    prefix_len = len(root_text.rstrip("\\/")) + 1          # "C:\x\Messy" + "\"

    # We walk with a "to do" list instead of a function calling itself
    # (recursion). It handles very deep folder trees without limits.
    to_visit = [root_text]

    while to_visit:
        folder = to_visit.pop()
        result.folder_count += 1
        is_root = folder == root_text                      # decided once per folder, not per file

        try:
            entries = list(os.scandir(folder))
        except PermissionError:
            result.skipped.append(Skipped(folder, "Permission denied"))
            continue
        except OSError as error:
            result.skipped.append(Skipped(folder, f"Could not read folder ({error.strerror})"))
            continue

        for entry in entries:
            _handle_entry(entry, prefix_len, is_root, result, to_visit)

        if on_progress:
            on_progress(len(result.files))

    result.duration_seconds = round(time.perf_counter() - started, 3)
    return result


def _handle_entry(entry, prefix_len, is_loose, result, to_visit):
    """Decide what to do with one item found in a folder."""
    try:
        # Links and junctions can point outside the selected folder: never follow.
        if entry.is_symlink() or entry.is_junction():
            result.skipped.append(Skipped(entry.path, "Shortcut link or junction (not followed)"))
            return

        if entry.is_dir(follow_symlinks=False):
            if safety.should_skip_during_scan(entry.path):
                result.skipped.append(Skipped(entry.path, "FOLIO's own folder"))
            else:
                to_visit.append(entry.path)
            return

        if not entry.is_file(follow_symlinks=False):
            return  # something exotic (device, pipe...) — ignore it

        # On Windows this information comes from the folder listing itself,
        # so it is fast and does not open the file.
        info = entry.stat(follow_symlinks=False)
    except OSError as error:
        result.skipped.append(Skipped(entry.path, f"Could not read file info ({error.strerror})"))
        return

    attributes = getattr(info, "st_file_attributes", 0)
    extension = os.path.splitext(entry.name)[1].lower()
    if extension == ".":                                    # "file." has no real extension
        extension = ""

    result.files.append(FileRecord(
        name=entry.name,
        extension=extension,
        size=info.st_size,
        modified=datetime.fromtimestamp(info.st_mtime).isoformat(timespec="seconds"),
        modified_ts=info.st_mtime,
        path=entry.path,
        relative_path=entry.path[prefix_len:],
        is_loose=is_loose,
        hidden_or_system=safety.is_hidden_or_system(attributes),
        cloud_only=safety.is_cloud_placeholder(attributes),
    ))


# --- Terminal test --------------------------------------------------------------

def _format_size(size: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print('Usage: python scanner.py "C:\\path\\to\\folder"')
        sys.exit(1)

    try:
        res = scan(sys.argv[1])
    except safety.UnsafePathError as error:
        print("Refused:", error)
        sys.exit(1)

    loose = [f for f in res.files if f.is_loose]
    print(f"Scanned {res.root}")
    print(f"  {len(res.files)} files in {res.folder_count} folders, {res.duration_seconds}s")
    print(f"  {len(loose)} loose files (candidates for organizing)\n")
    for f in sorted(res.files, key=lambda f: f.relative_path.lower()):
        flags = " ".join(flag for flag, on in (("LOOSE", f.is_loose),
                                               ("HIDDEN/SYSTEM", f.hidden_or_system),
                                               ("CLOUD", f.cloud_only)) if on)
        print(f"  {f.relative_path:<45} {_format_size(f.size):>8}  {f.modified[:10]} {f.extension:<8} {flags}")
    if res.skipped:
        print("\nSkipped:")
        for s in res.skipped:
            print(f"  {s.path}  ->  {s.reason}")
