"""
safety.py — the rules that protect the user's files.

Every other module asks this one before trusting a path. Keeping the rules
in one place means there is exactly one file to read, test and trust.

Nothing in this module reads file contents or changes anything on disk.
"""

import os
import stat
import sys
from pathlib import Path

# --- Where FOLIO lives --------------------------------------------------------

# Two kinds of "where FOLIO lives":
#   APP_DIR       FOLIO's own folder, protected from scanning (never organized).
#   RESOURCE_DIR  where the interface files (templates/, static/) are.
# From source they're the same folder. In the packaged app (Folio.exe, built
# with PyInstaller) the program sits in its install folder and its files are
# unpacked in a subfolder of it (sys._MEIPASS): the whole install is protected.
FROZEN = getattr(sys, "frozen", False)
if FROZEN:
    APP_DIR = Path(sys.executable).resolve().parent
    RESOURCE_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR)).resolve()
else:
    APP_DIR = RESOURCE_DIR = Path(__file__).resolve().parent

# Where FOLIO stores operation history. %LOCALAPPDATA% is Windows' standard
# per-user location for app data (usually C:\Users\<you>\AppData\Local).
APP_DATA_DIR = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "FOLIO"


# --- Windows file attributes ----------------------------------------------------
# Windows stores extra "flags" on every file. We read a few of them.
# (The numbers come from Microsoft's documentation.)

FILE_ATTRIBUTE_HIDDEN = stat.FILE_ATTRIBUTE_HIDDEN          # 0x2
FILE_ATTRIBUTE_SYSTEM = stat.FILE_ATTRIBUTE_SYSTEM          # 0x4
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000             # OneDrive "online-only"


class UnsafePathError(Exception):
    """Raised when a folder must not be scanned or organized."""


# --- Path helpers ------------------------------------------------------------------

def _norm(path) -> str:
    """Absolute, lower-case form of a path, for comparisons.

    Windows ignores letter case in paths (C:\\Users == c:\\users), so we
    must ignore it too when comparing.
    """
    return os.path.normcase(os.path.abspath(path))


def is_inside(path, folder) -> bool:
    """True if `path` is `folder` itself or anywhere beneath it."""
    p, f = _norm(path), _norm(folder)
    return p == f or p.startswith(f.rstrip("\\/") + os.sep)


def is_link_or_junction(path) -> bool:
    """True for symbolic links and directory junctions.

    Both are "doors" that can lead anywhere on the disk. FOLIO never walks
    through them, so it can never leave the folder the user selected.
    """
    p = Path(path)
    try:
        return p.is_symlink() or p.is_junction()
    except OSError:
        return True  # if we can't tell, treat it as unsafe


def is_cloud_placeholder(attributes: int) -> bool:
    """True if the file's content is not on the disk (e.g. OneDrive online-only).

    Reading such a file would make Windows download it, so later stages
    (hashing) must leave it alone.
    """
    return bool(attributes & (FILE_ATTRIBUTE_OFFLINE
                              | FILE_ATTRIBUTE_RECALL_ON_OPEN
                              | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS))


def is_hidden_or_system(attributes: int) -> bool:
    """True for files Windows marks hidden or system (desktop.ini, Thumbs.db...)."""
    return bool(attributes & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM))


# --- Protected locations -----------------------------------------------------------

def _env_path(name):
    value = os.environ.get(name)
    return Path(value) if value else None


def protected_trees() -> list[Path]:
    """Folders that must never be scanned — neither they nor anything inside."""
    candidates = [
        _env_path("SystemRoot"),          # C:\Windows
        _env_path("ProgramFiles"),        # C:\Program Files
        _env_path("ProgramFiles(x86)"),
        _env_path("ProgramData"),
        _env_path("APPDATA"),             # AppData\Roaming
        _env_path("LOCALAPPDATA"),        # AppData\Local (includes FOLIO's data)
        APP_DIR,                          # FOLIO's own code
        APP_DATA_DIR,                     # FOLIO's own history
    ]
    return [p for p in candidates if p is not None]


def protected_exact() -> list[Path]:
    """Folders too broad to organize directly (their subfolders are fine)."""
    return [Path.home()]  # C:\Users\<you> — but C:\Users\<you>\Downloads is OK


def should_skip_during_scan(directory) -> bool:
    """Subfolders the scanner must not enter, even inside a valid selection.

    Example: the user selects Desktop\\Projects, which contains FOLIO's own
    code folder. The selection is fine; FOLIO's folder inside it is skipped.
    """
    return any(is_inside(directory, p) for p in (APP_DIR, APP_DATA_DIR))


# --- The main gate -----------------------------------------------------------------

def validate_root(raw_path: str) -> Path:
    """Check a folder the user selected. Returns its real, absolute path.

    Raises UnsafePathError with a human-readable message if the folder
    must not be scanned.
    """
    text = (raw_path or "").strip().strip('"')
    if not text:
        raise UnsafePathError("No folder was selected.")

    path = Path(text).expanduser()
    if not path.is_absolute():
        raise UnsafePathError("Please provide a full folder path, such as C:\\Users\\you\\Downloads.")
    if not path.exists():
        raise UnsafePathError(f"This folder does not exist: {path}")
    if not path.is_dir():
        raise UnsafePathError(f"This is a file, not a folder: {path}")

    # resolve() follows links to the real location, so the checks below
    # apply to where the folder really is, not to a shortcut pointing at it.
    real = path.resolve(strict=True)

    if real.parent == real:
        raise UnsafePathError("FOLIO cannot organize an entire drive. Please choose a specific folder.")

    for protected in protected_exact():
        if _norm(real) == _norm(protected):
            raise UnsafePathError(
                "Your user folder is too broad to organize. Choose a folder inside it, such as Downloads.")

    for protected in protected_trees():
        if is_inside(real, protected):
            raise UnsafePathError(f"This is a protected location and cannot be organized: {protected}")

    return real
