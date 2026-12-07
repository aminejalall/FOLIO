"""
make_sample.py — builds a fake messy folder for testing FOLIO safely.

    python tools/make_sample.py            # creates ~/FOLIO_Sample
    python tools/make_sample.py --reset    # deletes it and builds it again

The sample is created OUTSIDE the project on purpose: FOLIO refuses to scan
its own folder. --reset only deletes a folder that contains the marker file
this script writes, so it can never delete anything you made yourself.
"""

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE = Path.home() / "FOLIO_Sample"
MESSY = BASE / "Messy"            # the folder you will select in FOLIO
OUTSIDE = BASE / "Outside"        # must NEVER appear in scan results
MARKER = BASE / ".folio_sample_marker"


def write(path: Path, content: bytes | str, days_old: int = 0):
    path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode() if isinstance(content, str) else content
    path.write_bytes(data)
    if days_old:
        ts = time.time() - days_old * 86400
        os.utime(path, (ts, ts))


def build():
    if BASE.exists():
        if not MARKER.exists():
            sys.exit(f"{BASE} exists and was not created by this script. Refusing to touch it.")
        if "--reset" not in sys.argv:
            sys.exit(f"{BASE} already exists. Use --reset to rebuild it.")
        # Remove the junction first so rmtree can't wander through it.
        link = MESSY / "Shortcut_to_outside"
        if link.exists() or link.is_junction():
            os.rmdir(link)  # removes only the junction, not its target
        shutil.rmtree(BASE)

    BASE.mkdir()
    MARKER.write_text("created by tools/make_sample.py")

    # Loose files — what FOLIO will propose to organize
    write(MESSY / "invoice_2026.pdf", "%PDF invoice 2026 v1")
    write(MESSY / "Invoice_2026 (1).pdf", "%PDF invoice 2026 v2 - different")
    write(MESSY / "invoice_2026_final.pdf", "%PDF invoice 2026 final")
    write(MESSY / "screenshot_92.png", b"\x89PNG screenshot 92")
    write(MESSY / "photo_final.jpg", b"\xff\xd8 same photo bytes")
    write(MESSY / "photo_final - Copy.jpg", b"\xff\xd8 same photo bytes")     # exact duplicate
    write(MESSY / "photo_other.jpg", b"\xff\xd8 diff photo bytes")            # same size, different content
    write(MESSY / "setup.exe", b"MZ installer")
    write(MESSY / "presentation.pptx", "PK pptx")
    write(MESSY / "budget.xlsx", "PK xlsx")
    write(MESSY / "invoice_march.xlsx", "PK invoice spreadsheet")              # related to the invoice PDFs
    write(MESSY / "archive.zip", "PK zip")
    write(MESSY / "song.mp3", b"ID3 song")
    write(MESSY / "clip.mp4", b"ftyp clip")
    write(MESSY / "notes.txt", "meeting notes", days_old=800)                 # old file
    write(MESSY / "mystery.xyz123", "unknown format")                         # unusual extension
    write(MESSY / "README", "no extension at all")
    write(MESSY / "saved_page.mhtml", "MIME single-file web page")
    write(MESSY / "article.html", "<html><img src='article_files/pic.png'></html>")   # "Webpage, Complete"...
    write(MESSY / "article_files" / "pic.png", b"\x89PNG article picture")             # ...and its folder
    write(MESSY / "empty.txt", "")                                            # zero bytes

    # A Windows system file that must never be moved
    ini = MESSY / "desktop.ini"
    write(ini, "[.ShellClassInfo]")
    subprocess.run(["attrib", "+h", "+s", str(ini)], check=True)

    # A Documents folder that already exists, with a name that will collide
    write(MESSY / "Documents" / "invoice_2026.pdf", "%PDF an older invoice already here")

    # Organized subfolders — scanned for stats, never reorganized
    write(MESSY / "Projects" / "website" / "index.html", "<html></html>")
    write(MESSY / "Projects" / "website" / "assets" / "logo.png", b"\x89PNG logo")
    write(MESSY / "Projects" / "photo_final.jpg", b"\xff\xd8 same photo bytes")  # duplicate in a subfolder
    (MESSY / "EmptyFolder").mkdir()

    # Something OUTSIDE the selected folder, plus a junction pointing to it
    write(OUTSIDE / "private.txt", "the scanner must never list this file")
    subprocess.run(["cmd", "/c", "mklink", "/J",
                    str(MESSY / "Shortcut_to_outside"), str(OUTSIDE)],
                   check=True, capture_output=True)

    print(f"Sample ready. Select this folder in FOLIO:\n  {MESSY}")


if __name__ == "__main__":
    build()
