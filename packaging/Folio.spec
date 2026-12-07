# -*- mode: python ; coding: utf-8 -*-
# PyInstaller recipe for Folio.exe. Build from the project folder with:
#
#     .\.venv\Scripts\python.exe -m PyInstaller packaging\Folio.spec --noconfirm --clean
#
# Result: dist\Folio\Folio.exe plus its parts (dist\Folio\_internal\).
# "Folder mode" (onedir): starts faster than a single self-extracting .exe and
# is flagged less often by antivirus software. The installer packs this folder.

from pathlib import Path

ROOT = Path(SPECPATH).parent          # the project folder (this file is in packaging\)

a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT)],
    # The interface: HTML template, CSS, JS, icons. Nothing else from the project.
    datas=[
        (str(ROOT / "templates"), "templates"),
        (str(ROOT / "static"), "static"),
    ],
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    # Not used by the packaged app: smaller download.
    excludes=["tkinter", "unittest", "pydoc", "test", "lib2to3"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Folio",
    icon=str(ROOT / "static" / "folio.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
    console=False,                    # a normal window app, no black console
    upx=False,                        # compressed .exe files trigger more antivirus false alarms
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    name="Folio",
    upx=False,
)
