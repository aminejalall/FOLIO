"""
history.py — FOLIO's memory. It RECORDS operations; it never moves files.

Every organization gets its own folder:

    %LOCALAPPDATA%\\FOLIO\\operations\\20261130-142501-a1b2c3\\
        plan.json      written ONCE, before any file moves: every intended move
        journal.jsonl  one line appended AFTER each thing that really happened
        meta.json      small summary (status, counts) for the History screen

This is a "write-ahead log": write down what you are about to do, do it,
then write down that it happened. If FOLIO crashes halfway, plan.json still
says what was intended and the journal says what was confirmed, so undo can
work out the rest by looking at the disk.
"""

import json
import os
import shutil
import uuid
from datetime import datetime
from pathlib import Path

import safety

OPS_DIR = safety.APP_DATA_DIR / "operations"

# Statuses an operation can have
RUNNING = "running"                       # in progress (or crashed, until next start)
COMPLETED = "completed"
COMPLETED_WITH_ERRORS = "completed_with_errors"
FAILED = "failed"                         # nothing could be moved
INTERRUPTED = "interrupted"               # FOLIO stopped while it was running
UNDONE = "undone"
PARTIALLY_UNDONE = "partially_undone"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _write_json_atomic(path: Path, data) -> None:
    """Write JSON so the file is never half-written.

    We write a temporary file, force it onto the disk (fsync), then swap it
    into place with os.replace — an all-or-nothing operation.
    """
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


class Operation:
    """One recorded organization: its plan, its journal and its summary."""

    def __init__(self, folder: Path):
        self.dir = folder
        self.id = folder.name

    # --- reading -----------------------------------------------------------
    @property
    def plan(self) -> dict:
        return json.loads((self.dir / "plan.json").read_text(encoding="utf-8"))

    @property
    def meta(self) -> dict:
        return json.loads((self.dir / "meta.json").read_text(encoding="utf-8"))

    def journal(self) -> list[dict]:
        """Every journal line. A damaged last line (crash mid-write) is ignored."""
        entries = []
        path = self.dir / "journal.jsonl"
        if not path.exists():
            return entries
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        return entries

    # --- writing -----------------------------------------------------------
    def log(self, entry: dict) -> None:
        """Append one event to the journal and force it onto the disk."""
        entry = {"at": _now(), **entry}
        with open(self.dir / "journal.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def update_meta(self, **changes) -> dict:
        meta = {**self.meta, **changes}
        _write_json_atomic(self.dir / "meta.json", meta)
        return meta


def start_operation(root: str, moves: list[dict], folders_to_create: list[str]) -> Operation:
    """Create the record of an operation BEFORE anything moves."""
    OPS_DIR.mkdir(parents=True, exist_ok=True)
    op_id = f"{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
    folder = OPS_DIR / op_id
    folder.mkdir()

    _write_json_atomic(folder / "plan.json", {
        "id": op_id, "kind": "organize", "created": _now(), "root": root,
        "folders_to_create": folders_to_create,
        "moves": moves,           # [{"source", "destination", "name", "new_name", "category", "size", "mtime"}]
    })
    _write_json_atomic(folder / "meta.json", {
        "id": op_id, "kind": "organize", "created": _now(), "root": root,
        "status": RUNNING, "total": len(moves), "moved": 0, "failed": 0,
        "restored": 0, "undo_problems": 0, "finished": None, "undone_at": None,
    })
    (folder / "journal.jsonl").touch()
    return Operation(folder)


def load(op_id: str) -> Operation:
    """Find an operation by id. The id is checked so it can't point elsewhere."""
    folder = OPS_DIR / op_id
    if not op_id or os.sep in op_id or "/" in op_id or ".." in op_id or not (folder / "meta.json").exists():
        raise LookupError("This operation does not exist.")
    return Operation(folder)


def list_operations() -> list[dict]:
    """Summaries of every operation, newest first. Damaged records are skipped."""
    if not OPS_DIR.exists():
        return []
    metas = []
    for folder in OPS_DIR.iterdir():
        try:
            metas.append(Operation(folder).meta)
        except (OSError, json.JSONDecodeError):
            continue
    return sorted(metas, key=lambda m: m["id"], reverse=True)


def delete(op_id: str) -> None:
    """Forget one operation: remove ITS RECORD (plan, journal, summary).

    This never touches the user's files — only FOLIO's own record folder.
    Afterwards that operation can no longer be undone.
    """
    op = load(op_id)                                   # validates the id
    if op.meta["status"] == RUNNING:
        raise ValueError("This operation is still running.")
    # Belt and braces: the folder must be a direct child of OPS_DIR.
    if not safety.is_inside(op.dir, OPS_DIR) or os.path.normcase(str(op.dir.parent)) != os.path.normcase(str(OPS_DIR)):
        raise ValueError("Refusing to delete outside FOLIO's history folder.")
    shutil.rmtree(op.dir)


def clear() -> int:
    """Forget every finished operation. Returns how many were removed."""
    removed = 0
    for meta in list_operations():
        if meta["status"] != RUNNING:
            delete(meta["id"])
            removed += 1
    return removed


def recover_interrupted() -> int:
    """Called at start-up: anything still 'running' was cut off by a crash or
    a closed window. Mark it 'interrupted' so the user can undo it."""
    count = 0
    for meta in list_operations():
        if meta["status"] == RUNNING:
            Operation(OPS_DIR / meta["id"]).update_meta(status=INTERRUPTED, finished=_now())
            count += 1
    return count
