"""
organizer.py — everything that MOVES files, and nothing else does.

    build_proposal()  only data: "this file would go there". Changes nothing.
    execute()         moves the approved files, recording each move.
    undo()            puts them back, using the record.

Safety rules applied to every single move:
    - os.rename only. On Windows it REFUSES to replace an existing file, so
      an overwrite is impossible even if every check of ours failed.
    - Never copy-then-delete (shutil.move can do that across drives).
    - Each move is checked again at the moment it happens: the file must still
      exist, still be loose in the folder, and its destination must be free.

Try it from a terminal:
    python organizer.py "C:\\path\\to\\some\\folder"
"""

import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path

import analyzer
import history
import safety
import scanner

# os.rename only refuses to overwrite on Windows. Elsewhere it would replace
# files silently, so FOLIO refuses to move anything on other systems.
CAN_MOVE_SAFELY = os.name == "nt"

# Windows refuses most paths longer than this unless "long paths" is enabled.
MAX_PATH = 259


@dataclass
class Move:
    source: str            # where the file is now
    destination: str       # where it would go
    name: str              # original name
    new_name: str          # name at the destination (differs only on conflict)
    category: str
    reason: str            # why this category
    size: int
    conflict: str = ""     # explanation if the file had to be renamed


@dataclass
class Kept:
    path: str
    name: str
    reason: str            # why FOLIO leaves this file where it is


@dataclass
class Proposal:
    root: str
    created: str
    moves: list[Move] = field(default_factory=list)
    kept: list[Kept] = field(default_factory=list)
    folders_to_create: list[str] = field(default_factory=list)
    summary: dict = field(default_factory=dict)  # {"Images": {"count": 3, "size": 57}, ...}

    def to_dict(self) -> dict:
        return asdict(self)


# --- Rules for files that must stay where they are ------------------------------

WEB_PAGE_EXTENSIONS = {".html", ".htm"}


def _companion_folder(file: dict, root: Path) -> Path | None:
    """For "Webpage, Complete" saves: article.html needs the folder article_files\\."""
    if file["extension"] not in WEB_PAGE_EXTENSIONS:
        return None
    folder = root / (Path(file["name"]).stem + "_files")
    return folder if folder.is_dir() else None


def _keep_reason(file: dict, root: Path, excluded_paths, excluded_categories) -> str:
    """Return why a loose file must NOT move, or "" if it can move."""
    if file["path"] in excluded_paths:
        return "Excluded by you"
    if file["category"] in excluded_categories:
        return f"Category {file['category']} excluded by you"
    if file["hidden_or_system"]:
        return "Hidden or system file used by Windows"
    companion = _companion_folder(file, root)
    if companion:
        return (f"Saved web page: it needs the folder {companion.name}, "
                "which FOLIO does not move. Moving the page alone would break it")
    return ""


# --- Name conflicts ----------------------------------------------------------------

def _existing_names(folder: Path) -> set[str]:
    """Names already inside a destination folder (lower-cased: Windows ignores case)."""
    if not folder.is_dir():
        return set()
    try:
        return {entry.casefold() for entry in os.listdir(folder)}
    except OSError:
        return set()


def _free_name(name: str, taken: set[str]) -> str:
    """'photo.jpg' -> 'photo (2).jpg' -> 'photo (3).jpg' ... until it is free."""
    if name.casefold() not in taken:
        return name
    path = Path(name)
    stem, suffix = (path.stem, path.suffix) if path.suffix else (name, "")
    n = 2
    while f"{stem} ({n}){suffix}".casefold() in taken:
        n += 1
    return f"{stem} ({n}){suffix}"


# --- The proposal --------------------------------------------------------------------

def build_proposal(analysis: analyzer.AnalysisResult,
                   excluded_paths=(), excluded_categories=()) -> Proposal:
    """Propose a destination for every loose file.

    excluded_paths / excluded_categories come from the user's choices in the
    preview. The proposal is rebuilt from scratch each time, so excluding one
    file can free up a name for another.
    """
    root = Path(analysis.root)
    excluded_paths, excluded_categories = set(excluded_paths), set(excluded_categories)
    proposal = Proposal(root=str(root), created=datetime.now().isoformat(timespec="seconds"))

    taken_per_folder = {}     # category -> names already used in that folder
    summary = defaultdict(lambda: {"count": 0, "size": 0})

    # Sorted so the same folder always gives the same proposal.
    loose = sorted((f for f in analysis.files if f["is_loose"]), key=lambda f: f["name"].casefold())

    for f in loose:
        reason = _keep_reason(f, root, excluded_paths, excluded_categories)
        if reason:
            proposal.kept.append(Kept(f["path"], f["name"], reason))
            continue

        category = f["category"]
        folder = root / category

        # A FILE (not a folder) already has the category's name: we can't create the folder.
        if folder.exists() and not folder.is_dir():
            proposal.kept.append(Kept(f["path"], f["name"],
                                      f'A file named "{category}" already exists, so the folder cannot be created'))
            continue

        if category not in taken_per_folder:
            taken_per_folder[category] = _existing_names(folder)
            if not folder.exists():
                proposal.folders_to_create.append(str(folder))
        taken = taken_per_folder[category]

        new_name = _free_name(f["name"], taken)
        destination = folder / new_name

        if len(str(destination)) > MAX_PATH:
            proposal.kept.append(Kept(f["path"], f["name"], "The new path would be too long for Windows"))
            continue

        conflict = ""
        if new_name != f["name"]:
            conflict = f'"{f["name"]}" already exists in {category}, so it will be named "{new_name}"'

        taken.add(new_name.casefold())
        proposal.moves.append(Move(
            source=f["path"], destination=str(destination), name=f["name"], new_name=new_name,
            category=category, reason=f["category_reason"], size=f["size"], conflict=conflict,
        ))
        summary[category]["count"] += 1
        summary[category]["size"] += f["size"]

    proposal.summary = dict(summary)
    return proposal


# --- Execute ---------------------------------------------------------------------------

class MoveRefused(Exception):
    """A single move that FOLIO decided not to do (the rest continue)."""


def _same_path(a, b) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def execute(analysis: analyzer.AnalysisResult, excluded_paths=(), excluded_categories=(),
            report=None) -> dict:
    """Move every approved loose file into its category folder.

    The proposal is rebuilt HERE from the scan and the user's exclusions,
    so the interface can never send arbitrary paths to move.
    """
    if not CAN_MOVE_SAFELY:
        raise RuntimeError("FOLIO only moves files on Windows, where moves can never overwrite.")
    report = report or (lambda *a: None)
    proposal = build_proposal(analysis, excluded_paths, excluded_categories)
    if not proposal.moves:
        raise ValueError("Nothing to organize with the current selection.")
    root = safety.validate_root(proposal.root)     # still a safe folder?

    mtimes = {f["path"]: f["modified_ts"] for f in analysis.files}
    planned = [{"source": m.source, "destination": m.destination, "name": m.name, "new_name": m.new_name,
                "category": m.category, "size": m.size, "mtime": mtimes.get(m.source)} for m in proposal.moves]

    # 1. Write the full plan BEFORE touching anything.
    op = history.start_operation(str(root), planned, proposal.folders_to_create)

    moved, failures = 0, []
    for i, move in enumerate(planned):
        report("moving", i)
        try:
            destination, size, mtime = _move_one(move, root, op)
            # 3. Record that it really happened (after the move).
            op.log({"i": i, "event": "moved", "destination": str(destination), "size": size, "mtime": mtime})
            moved += 1
        except (OSError, MoveRefused) as error:
            reason = str(error) if isinstance(error, MoveRefused) else (error.strerror or str(error))
            op.log({"i": i, "event": "failed", "reason": reason})
            failures.append({"name": move["name"], "reason": reason})
    report("moving", len(planned))

    status = (history.COMPLETED if not failures
              else history.COMPLETED_WITH_ERRORS if moved else history.FAILED)
    meta = op.update_meta(status=status, moved=moved, failed=len(failures), finished=history._now())
    return {"operation": meta, "failures": failures}


def _move_one(move: dict, root: Path, op: history.Operation):
    """Re-check one move at the moment it happens, then rename. Returns (dest, size, mtime)."""
    source = Path(move["source"])
    folder = Path(move["destination"]).parent

    # The file must still be here, be a real file, and be loose in the root.
    if source.is_symlink() or not source.is_file():
        raise MoveRefused("The file is no longer there")
    if not _same_path(source.parent, root):
        raise MoveRefused("The file is not loose in the selected folder")
    # The destination folder must be a direct child of the root.
    if not _same_path(folder.parent, root) or safety.is_link_or_junction(folder):
        raise MoveRefused("Unsafe destination folder")

    # 2. Create the category folder if needed, and record that we created it
    #    (undo removes it again, but only if it ends up empty).
    if not folder.exists():
        folder.mkdir()
        op.log({"event": "folder_created", "path": str(folder)})
    elif not folder.is_dir():
        raise MoveRefused(f'A file named "{folder.name}" is in the way')

    # The destination might have been taken since the preview: pick a free name.
    destination = folder / move["new_name"]
    if destination.exists():
        destination = folder / _free_name(move["name"], _existing_names(folder))

    info = source.stat()
    os.rename(source, destination)          # raises FileExistsError rather than overwrite
    return destination, info.st_size, info.st_mtime


# --- Undo ------------------------------------------------------------------------------

def _restored_name(name: str, folder: Path) -> str:
    """'photo.jpg' -> 'photo (restored).jpg' -> 'photo (restored 2).jpg' ..."""
    taken = _existing_names(folder)
    path = Path(name)
    stem, suffix = (path.stem, path.suffix) if path.suffix else (name, "")
    candidate, n = f"{stem} (restored){suffix}", 2
    while candidate.casefold() in taken:
        candidate, n = f"{stem} (restored {n}){suffix}", n + 1
    return candidate


def undo(op_id: str, report=None) -> dict:
    """Put every file of an operation back where it was.

    Works file by file from the record, never from guesses about folders:
      - the file is where FOLIO put it, original spot free  -> moved back
      - the original spot is now taken by another file      -> restored next to it
                                                               as "name (restored).ext"
      - the file is gone from where FOLIO put it            -> reported, skipped
    Running undo again retries only what is still missing.
    """
    if not CAN_MOVE_SAFELY:
        raise RuntimeError("FOLIO only moves files on Windows, where moves can never overwrite.")
    report = report or (lambda *a: None)
    op = history.load(op_id)
    meta, plan, entries = op.meta, op.plan, op.journal()
    if meta["status"] == history.UNDONE:
        raise ValueError("This operation was already undone.")
    if meta["status"] == history.RUNNING:
        raise ValueError("This operation is still running.")

    moved = {e["i"]: e for e in entries if e.get("event") == "moved"}
    already = {e["i"] for e in entries if e.get("event") == "restored"}
    failed = {e["i"] for e in entries if e.get("event") == "failed"}
    created = [e["path"] for e in entries if e.get("event") == "folder_created"]

    # Which files need to go back?
    todo = []
    for i, move in enumerate(plan["moves"]):
        if i in already or i in failed:
            continue
        if i in moved:
            todo.append((i, move, moved[i]["destination"]))
            continue
        # Not in the journal: maybe moved just before a crash (journal line never
        # written). Trust the disk only if it clearly matches: the file sits at
        # its planned destination, has the planned size, and the source is empty.
        planned = Path(move["destination"])
        if (planned.is_file() and not Path(move["source"]).exists()
                and planned.stat().st_size == move["size"]):
            todo.append((i, move, str(planned)))

    op.log({"event": "undo_started"})
    restored, renamed, problems = 0, [], []
    for step, (i, move, where) in enumerate(reversed(todo)):
        report("restoring", step)
        current, original = Path(where), Path(move["source"])
        try:
            if current.is_symlink() or not current.is_file():
                raise MoveRefused("It is no longer where I put it")
            if not original.parent.is_dir():
                raise MoveRefused("Its original folder no longer exists")
            target = original
            if original.exists():          # someone else is in its old spot: keep both
                target = original.parent / _restored_name(original.name, original.parent)
            os.rename(current, target)
            op.log({"i": i, "event": "restored", "to": str(target)})
            restored += 1
            if target != original:
                renamed.append({"name": move["name"], "restored_as": target.name})
        except (OSError, MoveRefused) as error:
            reason = str(error) if isinstance(error, MoveRefused) else (error.strerror or str(error))
            op.log({"i": i, "event": "undo_failed", "reason": reason})
            problems.append({"name": move["name"], "reason": reason})
    report("restoring", len(todo))

    # Remove the category folders this operation created — only if now empty.
    # os.rmdir refuses non-empty folders, so this can never delete a file.
    for folder in reversed(created):
        try:
            os.rmdir(folder)
            op.log({"event": "folder_removed", "path": folder})
        except OSError:
            pass

    status = history.UNDONE if not problems else history.PARTIALLY_UNDONE
    meta = op.update_meta(status=status, restored=meta.get("restored", 0) + restored,
                          undo_problems=len(problems), undone_at=history._now())
    return {"operation": meta, "renamed": renamed, "problems": problems}


# --- Terminal test --------------------------------------------------------------

if __name__ == "__main__":
    if len(sys.argv) != 2:
        print('Usage: python organizer.py "C:\\path\\to\\folder"')
        sys.exit(1)
    try:
        prop = build_proposal(analyzer.analyze(scanner.scan(sys.argv[1])))
    except safety.UnsafePathError as error:
        print("Refused:", error)
        sys.exit(1)

    print(f"Proposal for {prop.root}")
    print(f"  {len(prop.moves)} files would move, {len(prop.kept)} stay in place")
    print(f"  New folders: {', '.join(Path(p).name for p in prop.folders_to_create) or 'none'}\n")

    by_category = defaultdict(list)
    for m in prop.moves:
        by_category[m.category].append(m)
    for category in sorted(by_category):
        info = prop.summary[category]
        print(f"{category}/  ({info['count']} files, {scanner._format_size(info['size'])})")
        for m in by_category[category]:
            note = f"   <- renamed from {m.name}" if m.conflict else ""
            print(f"    {m.new_name}{note}")

    if prop.kept:
        print("\nStaying in place:")
        for k in prop.kept:
            print(f"  {k.name:<20} {k.reason}")
