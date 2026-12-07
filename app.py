"""
app.py — FOLIO's entry point: the Flask API and the desktop window.

    python app.py             # opens FOLIO in its own window (normal use)
    python app.py --browser   # runs in your web browser (handy for debugging)

This file stays thin on purpose: each route checks the request, calls the
right module (scanner, analyzer, organizer...) and returns JSON.
"""

import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time

from flask import Flask, abort, jsonify, render_template, request
from werkzeug.serving import make_server

import analyzer
import history
import jobs
import organizer
import safety
import scanner

# root_path: where templates/ and static/ are (a different place in Folio.exe).
app = Flask(__name__, root_path=str(safety.RESOURCE_DIR))
# Flask sorts every JSON key by default; on big scans that's pure wasted time.
app.json.sort_keys = False

# A random secret created at every launch. The page receives it and must send
# it back with every API call. Other websites open in a browser cannot read our
# page, so they cannot know the token — and their requests are refused.
TOKEN = secrets.token_urlsafe(32)

# The pywebview window, once it exists (None in --browser mode).
window = None


# --- Security checks on every request ---------------------------------------------

@app.before_request
def check_request():
    # Only accept requests addressed to this computer. This blocks a trick
    # called "DNS rebinding", where a website pretends to be 127.0.0.1.
    if request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
        abort(403)
    # compare_digest takes the same time whatever the guess, so timing can't leak the token.
    if request.path.startswith("/api/") and not secrets.compare_digest(
            request.headers.get("X-Folio-Token", ""), TOKEN):
        abort(403)


# The page may only run Folio's own files, talk only to this local server, and
# can't be shown inside another site's page (which could trick clicks on it).
# Styles allow inline values because the interface sets sizes and colours on
# elements (style="--s:52px"); scripts don't, so injected code can't run.
SECURITY_HEADERS = {
    "Content-Security-Policy": "; ".join([
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data: blob:",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    ]),
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
}


@app.after_request
def add_security_headers(response):
    response.headers.update(SECURITY_HEADERS)
    return response


@app.errorhandler(safety.UnsafePathError)
def unsafe_path(error):
    # Any route can raise UnsafePathError; this turns it into a clean JSON answer.
    return jsonify(error=str(error)), 400


# --- Pages ---------------------------------------------------------------------------

@app.get("/")
def index():
    return render_template("index.html", token=TOKEN)


# --- API -------------------------------------------------------------------------------

@app.post("/api/pick-folder")
def pick_folder():
    """Open the native Windows folder picker. Returns {"path": "..."} or {"path": null}."""
    if window is not None:
        import webview
        chosen = window.create_file_dialog(webview.FileDialog.FOLDER)
        return jsonify(path=chosen[0] if chosen else None)
    return jsonify(path=_pick_folder_with_tkinter())


@app.post("/api/scan")
def start_scan():
    """Start scanning + analyzing a folder. Returns {"job_id": "..."} immediately."""
    path = (request.get_json(silent=True) or {}).get("path", "")
    root = safety.validate_root(path)   # refuse unsafe folders right away, before starting

    def work(report):
        report("scanning")
        scan = scanner.scan(str(root), on_progress=lambda n: report("scanning", n))
        report("hashing")
        return analyzer.analyze(scan, on_progress=lambda n: report("hashing", n))

    return jsonify(job_id=jobs.start("scan", work))


@app.get("/api/jobs/<job_id>")
def job_status(job_id):
    """Progress of a job. When it is done, also includes its result."""
    job = jobs.get(job_id)
    if job is None:
        return jsonify(error="Unknown job"), 404
    answer = {"id": job.id, "kind": job.kind, "status": job.status,
              "phase": job.phase, "progress": job.progress, "error": job.error,
              "seconds": round((job.finished or time.time()) - job.started, 2)}
    if job.status == "done":
        # A scan can describe 100,000+ files: send it packed (see to_compact).
        if hasattr(job.result, "to_compact"):
            answer["result"] = job.result.to_compact()
        elif hasattr(job.result, "to_dict"):
            answer["result"] = job.result.to_dict()
        else:
            answer["result"] = job.result
    return jsonify(answer)


@app.post("/api/jobs/<job_id>/cancel")
def job_cancel(job_id):
    """Stop a running scan (moves and undos can't be stopped halfway)."""
    return jsonify(cancelled=jobs.cancel(job_id))


@app.post("/api/proposal")
def proposal():
    """Build a proposal from a finished scan job, with the user's exclusions."""
    body = request.get_json(silent=True) or {}
    job = jobs.get(body.get("job_id", ""))
    if job is None or job.kind != "scan" or job.status != "done":
        return jsonify(error="Scan results not found. Please scan the folder again."), 404
    plan = organizer.build_proposal(job.result,
                                    excluded_paths=body.get("excluded_paths", []),
                                    excluded_categories=body.get("excluded_categories", []))
    return jsonify(plan.to_dict())


def _finished_scan(job_id):
    job = jobs.get(job_id or "")
    return job if job and job.kind == "scan" and job.status == "done" else None


@app.post("/api/execute")
def execute():
    """Move the approved files. The plan is rebuilt on the Python side from the
    scan and the exclusions, so this endpoint never receives paths to move."""
    body = request.get_json(silent=True) or {}
    scan_job = _finished_scan(body.get("job_id"))
    if scan_job is None:
        return jsonify(error="Scan results not found. Please scan the folder again."), 404
    if jobs.any_running("execute", "undo"):
        return jsonify(error="I'm already moving files. One thing at a time."), 409
    if scan_job.id in _used_scans:
        return jsonify(error="This scan was already used. Please rescan the folder first."), 409
    _used_scans.add(scan_job.id)

    def work(report):
        try:
            return organizer.execute(scan_job.result, body.get("excluded_paths", []),
                                     body.get("excluded_categories", []), report)
        except (ValueError, RuntimeError, safety.UnsafePathError):
            _used_scans.discard(scan_job.id)   # refused before moving anything: allow a retry
            raise

    return jsonify(job_id=jobs.start("execute", work))


# Scans that were already executed. A scan describes the folder BEFORE
# organizing; executing the same scan twice would rely on stale data.
_used_scans = set()


@app.get("/api/history")
def history_list():
    return jsonify(operations=history.list_operations())


@app.delete("/api/history/<op_id>")
def history_delete(op_id):
    """Forget one operation's record. The user's files are never touched."""
    if jobs.any_running("execute", "undo"):
        return jsonify(error="I'm moving files right now. Try again in a moment."), 409
    try:
        history.delete(op_id)
    except LookupError as error:
        return jsonify(error=str(error)), 404
    except ValueError as error:
        return jsonify(error=str(error)), 409
    return jsonify(deleted=op_id)


@app.delete("/api/history")
def history_clear():
    """Forget every finished operation's record."""
    if jobs.any_running("execute", "undo"):
        return jsonify(error="I'm moving files right now. Try again in a moment."), 409
    return jsonify(deleted=history.clear())


@app.post("/api/open-records")
def open_records():
    """Show FOLIO's history folder in Windows Explorer (e.g. to back it up)."""
    history.OPS_DIR.mkdir(parents=True, exist_ok=True)
    os.startfile(history.OPS_DIR)
    return jsonify(path=str(history.OPS_DIR))


@app.post("/api/undo/<op_id>")
def undo(op_id):
    if jobs.any_running("execute", "undo"):
        return jsonify(error="I'm already moving files. One thing at a time."), 409
    try:
        history.load(op_id)
    except LookupError as error:
        return jsonify(error=str(error)), 404
    return jsonify(job_id=jobs.start("undo", lambda report: organizer.undo(op_id, report)))


# --- Helpers ------------------------------------------------------------------------

def _pick_folder_with_tkinter():
    """Folder picker for --browser mode, run in a separate process so the
    dialog can't interfere with the server."""
    code = ("import tkinter as tk; from tkinter import filedialog; r = tk.Tk(); r.withdraw(); "
            "r.attributes('-topmost', True); print(filedialog.askdirectory(title='Choose a folder for FOLIO'))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True).stdout.strip()
    return out or None


def _free_port() -> int:
    """Ask Windows for any unused port number."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# --- Launch --------------------------------------------------------------------------

def main():
    global window
    # Folio.exe has no console: Python's output streams are missing there, so
    # send them nowhere instead of letting a stray print() or log line fail.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    # Anything still "running" was cut off last time (crash, closed window).
    recovered = history.recover_interrupted()
    if recovered:
        print(f"Marked {recovered} interrupted operation(s); they can be undone from History.")

    # Browser mode is a developer tool (it re-launches Python for the folder
    # picker), so the packaged app always opens its own window.
    if "--browser" in sys.argv and not safety.FROZEN:
        print("FOLIO running at http://127.0.0.1:5000  (Ctrl+C to stop)")
        app.run(host="127.0.0.1", port=5000, debug=False)
        return

    import webview  # imported here so --browser mode works even without pywebview

    port = _free_port()
    server = make_server("127.0.0.1", port, app, threaded=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    window = webview.create_window("Folio", f"http://127.0.0.1:{port}/",
                                   width=1280, height=860, min_size=(360, 560),
                                   background_color="#060708")

    # Closing while files are moving would stop halfway. Nothing would be lost
    # (the journal + recovery handle it), but ask first. pywebview runs this
    # handler just before it checks `confirm_close`, so we switch the built-in
    # confirmation on only while a move or undo is running.
    def on_closing():
        window.confirm_close = jobs.any_running("execute", "undo")
    window.events.closing += on_closing

    # Drag-and-drop: a browser hides the real path of dropped items, but when
    # Python listens for "drop", pywebview (WebView2) hands us the full path.
    window.events.loaded += lambda: _listen_for_drops(window)

    webview.start(icon=str(safety.RESOURCE_DIR / "static" / "folio.ico"), localization={"global.quitConfirmation":
        "Folio is still moving files. If you close now it stops halfway: nothing is lost, "
        "and you can undo what was done from History. Close anyway?"})
    # webview.start() blocks until the window is closed
    server.shutdown()


def drop_payload(files: list[dict]) -> dict:
    """Turn pywebview's dropped-file list into what the page needs.

    Each item may carry 'pywebviewFullPath' (the real path on disk). A dropped
    FILE means "the folder it lives in". Only the first item is used.
    """
    paths = [f["pywebviewFullPath"] for f in files if f.get("pywebviewFullPath")]
    if not paths:
        return {"path": None, "kind": None, "name": None, "count": len(files)}
    path = paths[0]
    kind = "folder" if os.path.isdir(path) else "file"
    return {"path": path if kind == "folder" else os.path.dirname(path),
            "kind": kind, "name": os.path.basename(path.rstrip("\\/")), "count": len(paths)}


_drop_listener_added = False


def _listen_for_drops(window):
    global _drop_listener_added
    if _drop_listener_added:          # "loaded" can fire again; listen only once
        return
    _drop_listener_added = True
    from webview.dom import DOMEventHandler

    def on_drop(event):
        files = (event.get("dataTransfer") or {}).get("files") or []
        # Hand it to the page. json.dumps makes the path safe to put in JavaScript.
        window.evaluate_js(f"window.folioDropped({json.dumps(drop_payload(files))})")

    # prevent_default stops the window from trying to open the file itself.
    window.dom.document.events.drop += DOMEventHandler(on_drop, prevent_default=True, stop_propagation=True)



if __name__ == "__main__":
    main()
