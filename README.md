<p align="center">
  <img src="assets/logo/v2/png/folio-icon-dark-256.png" width="128" height="128" alt="Folio">
</p>

<h1 align="center">Folio</h1>

<p align="center"><b>Tidy any folder. Undo anytime.</b></p>

<p align="center">
  <!-- Direct link to the installer: update the version here at each release. -->
  <a href="https://github.com/aminejalall/FOLIO/releases/download/v1.0.0/Folio-Setup-1.0.0.exe">
    <img src="docs/download-button.svg" width="320" height="64" alt="Download Folio for Windows">
  </a>
</p>

<p align="center"><sub>Free · Offline · Windows 10 &amp; 11 · version 1.0.0 · <a href="https://github.com/aminejalall/FOLIO/releases">all releases</a></sub></p>

---

**Folio tidies a folder for you, and puts everything back if you don't like the result.**

Folio is a small offline desktop app for Windows. You hand it a folder. It reads the files, shows them to you, proposes a clean structure, and moves files only after you approve. Every move is written down first, so any organization can be undone.

No internet, no account, no AI service, no subscription. Nothing leaves your computer.

![Folio, home screen](docs/screenshots/home-dark.png)

| Library | Plan |
|---|---|
| ![Library](docs/screenshots/library.png) | ![Plan](docs/screenshots/plan.png) |

## Download

Get **Folio-Setup.exe** from the [Releases page](../../releases) and run it. It installs for your account only (no administrator password), with a Start menu entry and a normal uninstaller. Windows 10 or 11, 64-bit.

The first time, Windows may show *"Windows protected your PC"*: Folio is a free app from an independent author without a paid code-signing certificate. Click **More info**, then **Run anyway**. The whole source code is here to read.

---

## What Folio promises

- **It never deletes a file** and never changes a file's contents.
- **It never overwrites anything.** If a name is taken, the incoming file gets `name (2).ext`.
- **It moves nothing without your approval**, and you can untick any file or category.
- **It only organizes loose files**, the ones sitting directly in the folder you chose. Your existing subfolders stay exactly as they are.
- **It leaves alone** Windows system files (`desktop.ini`…) and saved web pages that need their `_files` folder.
- **It never leaves the folder you chose**: it doesn't follow shortcuts, links or junctions, and it refuses whole drives, Windows, Program Files and your user folder itself.
- **Every organization can be undone**, file by file. If a file's old spot is taken by then, both files are kept.

---

## First-time setup

You need **Python 3.11 or newer** ([python.org](https://www.python.org/downloads/)). Open PowerShell **in the project folder**, then:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

This creates a private Python environment for Folio (`.venv`) and installs its two dependencies:

| Package | Why |
|---|---|
| **Flask** | the small local web server that connects the interface to the Python code |
| **pywebview** | opens Folio in its own desktop window (using Edge WebView2, built into Windows 11) |

Everything else comes with Python.

## Launching Folio

- **Double-click `Folio.bat`** in the project folder. Folio opens in its own window, with no console.
- **Desktop shortcut with Folio's icon** (run once):

  ```powershell
  powershell -ExecutionPolicy Bypass -File tools\create_shortcut.ps1
  ```

- **From a terminal** (you'll see log lines, useful when something goes wrong):

  ```powershell
  .\.venv\Scripts\python.exe app.py
  ```

- **In your web browser** instead of a window (for development, with the browser's debugging tools):

  ```powershell
  .\.venv\Scripts\python.exe app.py --browser
  ```

  Then open <http://127.0.0.1:5000>.

## Using Folio

1. **Folder.** Click the big folder, **drag a folder onto the window** (from any screen), or paste a path. Dropping a file means "the folder it's in". Folio reads names, sizes and dates. Nothing changes.
2. **Library.** Browse your files on the 3D **Shelf** (scroll, drag, or click the coloured map), or switch to **Chart** or **List**. Click a file and Folio brings you its details. **Findings** lists duplicates, similar names, related documents, old files, and anything Folio couldn't read.
3. **Plan.** See *Now* and *After* side by side. Untick any file or whole category. Renamed files are explained.
4. **Organize.** Confirm, watch the progress, done. You can undo right away, or later from **History** (the clock icon).

Try it first on the sample folder, never on your real Downloads:

```powershell
.\.venv\Scripts\python.exe tools\make_sample.py
```

This creates `%USERPROFILE%\FOLIO_Sample\Messy`, full of tricky cases. Run it again with `--reset` to rebuild it.

---

## History: where it lives and how to back it up

Folio's memory is in:

```
%LOCALAPPDATA%\FOLIO\operations\
```

In **History**, the **Open records folder** button opens it in Explorer. Each organization has its own folder, named by date and time:

```
20261130-180701-a1b2c3\
    plan.json      every intended move, written BEFORE anything moves
    journal.jsonl  one line per thing that really happened, written right after it
    meta.json      the short summary the History screen shows
```

- **Back up:** close Folio, then copy the whole `operations` folder somewhere safe (a USB drive, cloud storage…).
- **Restore:** close Folio, then copy the folders back into `%LOCALAPPDATA%\FOLIO\operations\`.
- **Forget operations:** in History, the trash icon on a row forgets that one operation, and **Clear history** forgets all of them. This only removes Folio's records; your files never move. A forgotten operation can't be undone anymore, and Folio says so before you confirm.
- **Don't edit these files by hand.** Undo trusts them.

> Undo needs the files to still be where Folio put them. If you move or rename an organized file yourself, undo reports it and restores everything else. Put the file back and click **Retry undo**.

---

## How it works (technical overview)

### The big picture

```
┌──────────── Folio window (pywebview / WebView2) ────────────┐
│  templates/index.html + static/css/style.css + static/js/app.js
│        │  fetch("/api/…")  + secret token, JSON in & out
│        ▼
│  app.py  (Flask, 127.0.0.1 only)      jobs.py (background work + progress)
│        │
│  safety.py ── scanner.py ── analyzer.py ── organizer.py ── history.py
└──────────────────────────────┬───────────────────────────────┘
                               ▼
                 your folder        %LOCALAPPDATA%\FOLIO\operations
```

The interface never touches files. It asks Python through a small API, and Python answers with JSON. Slow work (scanning, moving) runs in a background thread, and the interface **polls** for progress every 250 ms.

### Modules

| File | Responsibility |
|---|---|
| `app.py` | Flask routes, security checks, opening the window. Deliberately thin. |
| `safety.py` | Every safety rule in one place: protected folders, links and junctions, "is this inside the chosen folder?" |
| `scanner.py` | Walks the folder **read-only** and records each file's name, size, date and Windows flags. Skips links, junctions and unreadable folders. |
| `analyzer.py` | Categories from a readable extension table; duplicates that involve a loose file ("this download already exists"), found in three cheap-to-expensive passes (same size → quick fingerprint of the first and last 64 KB → full SHA-256 only where those match), reading files 8 at a time; large, old, similar and related files. Every conclusion comes with a plain-language reason. |
| `organizer.py` | **The only module that moves files**: builds the proposal, executes it, undoes it. |
| `history.py` | **Records only**: the plan, the journal, the summaries, crash recovery. |
| `jobs.py` | Runs work in the background and tracks progress. |
| `static/js/app.js` | The interface: Folio's moods, the 3D shelf, the plan, dialogs, History. |
| `static/js/vendor/liquid-glass.js` | The glass refraction effect (MIT licence, see below). |

### Safety design, in short

- **Moves use `os.rename`, never copy-then-delete.** On Windows, `os.rename` *refuses* to replace an existing file, so an overwrite is impossible even if every other check failed. Folio refuses to move files on other systems, where this guarantee doesn't hold.
- **Every move is checked again at the moment it happens.** The file must still exist, still be loose in the folder, and have a free destination.
- **Python rebuilds the plan itself** from the scan and your exclusions. The interface never sends file paths to move.
- **A write-ahead log.** The plan is written *before* anything moves, and each move is journaled *right after* it happens and forced onto the disk (`fsync`). If Folio crashes or the window is closed mid-way, the next start marks the operation **Interrupted**, and undo can finish the job. It even recovers a move whose journal line never got written, by checking the disk.
- **Undo goes file by file, in reverse order.** It never deletes: folders Folio created are removed only if they're empty (`os.rmdir` refuses otherwise).
- **The local server only answers this computer** (`127.0.0.1`), checks the `Host` header, and requires a random token created at every launch. Other websites open in a browser can't drive it.
- **Closing the window while files are moving asks first.**

### Performance

- The shelf only draws the sheets that are on screen (about 75 at a time), so it scrolls smoothly through tens of thousands of files.
- The Plan collapses big categories and caps long lists.
- Liquid glass is only used on small elements: its cost grows with the element's size.
- The scanner treats paths as plain text in its per-file loop (pathlib was ~10x slower at 100k files), and scan results travel to the interface packed as columns, not one object per file.
- Measured: a real Downloads folder with 108,000 files (one subfolder holding a 100,000-file software project) appears in about 3.7 s; 5,000 loose files organize in 4.8 s and undo in 4.5 s.
- **Stop** is available while Folio reads a folder. (Moving files and undo can't be stopped halfway, on purpose.)

---

## Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

There are 28 tests, built on Python's standard `unittest`. Each one creates its own throwaway folder under `%USERPROFILE%\FOLIO_Sample\_tests` and deletes it afterwards. The test history is kept apart from your real one. The core check is a **SHA-256 fingerprint** of every file before and after, which proves that nothing was lost, duplicated or changed.

- `tests/test_organize_undo.py`: organize without loss or overwrite; plan and journal written; a destination taken after the preview; a locked file; exclusions; nothing to organize; undo restores the exact original tree; undo twice refused; undo conflicts keep both files; a file moved by the user; folders with the user's files never removed; a crash midway; a crash between a move and its journal line.
- `tests/test_scan_safety.py`: protected and invalid folders refused; junctions not followed; a permission-denied folder reported while the scan continues; empty folders; unusual names and extensions; duplicates need identical content; system files and saved web pages stay put; name conflicts ignore letter case; a file blocking a category folder.

---

## Building Folio.exe

People who download Folio don't need Python: the app is packed into a normal Windows program with [PyInstaller](https://pyinstaller.org) (a build tool only, never shipped). Once, in the project folder:

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
```

Then, for each build:

```powershell
.\.venv\Scripts\python.exe -m PyInstaller packaging\Folio.spec --noconfirm --clean
```

The result is the folder `dist\Folio\` (about 30 MB): `Folio.exe` and its parts in `_internal\`. The whole folder is the app; `Folio.exe` alone won't run. `build\` holds temporary files and can be deleted.

- The recipe is `packaging\Folio.spec`: it packs only `app.py` and the modules it uses, `templates\` and `static\`.
- Version and description shown in the file's Properties come from `packaging\version_info.txt`: update the version there for each release.
- The packaged app protects its own install folder, finds its interface files inside `_internal\`, keeps its history in `%LOCALAPPDATA%\FOLIO` like before, and always opens in its own window (`--browser` is for development only).

### The installer (Folio-Setup.exe)

The file people download. It's made with [Inno Setup](https://jrsoftware.org/isinfo.php) (free; installed once on the build PC, never shipped). After building `dist\Folio\`:

```powershell
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" packaging\Folio.iss
```

Result: `dist\installer\Folio-Setup-1.0.0.exe` (about 15 MB). The recipe is `packaging\Folio.iss`.

- Installs **for the current user only** (`%LOCALAPPDATA%\Programs\Folio`): no administrator password.
- Adds a Start menu entry, an optional desktop icon, an entry in *Settings › Apps* to uninstall, and offers to launch Folio at the end.
- **Uninstalling keeps Folio's history** (`%LOCALAPPDATA%\FOLIO`), so past organizations can still be undone after a reinstall.
- Checks for **Microsoft Edge WebView2** (built into Windows 11) and explains where to get it if it's missing.
- **For a new release:** raise the version in `packaging\Folio.iss` (`AppVersion`) and `packaging\version_info.txt`, rebuild Folio.exe, then the installer, and update the download link at the top of this README. Never change `AppId`: it's how Windows recognises an update of the same app.

---

## Limits, and ideas for later

- Windows only (that's where moves are guaranteed never to overwrite).
- Only loose files are organized. Opt-in subfolders could come later; app install folders would need protecting.
- Categories come from file extensions. Ideas that need no paid AI: name patterns (WhatsApp photos, screenshots), date subfolders (`Images/2026`), photo and PDF metadata, learning from your exclusions, or an optional free local model.
- Shortcuts (`.lnk`, `.url`) currently go to Other.
- Drag-and-drop only works in the Folio window: a normal browser (`--browser` mode) hides where dropped items come from.
- A packaged `.exe` (e.g. PyInstaller) isn't built yet.

## Licence

Folio is **free software for noncommercial use**, © 2026 Jalal Mohamed Amine, under the [PolyForm Noncommercial License 1.0.0](LICENSE.md), plus a permission to use the official app anywhere, including at work.

- ✅ Use Folio for free, at home or at work.
- ✅ Change the code, make your own versions and share them for free, keeping the credit and the licence.
- ❌ Don't sell it or use its code to make money.

## Credits

- Built with the help of Claude (AI), by Anthropic.
- Liquid glass effect: [deepika-builds/liquid-glass](https://github.com/deepika-builds/liquid-glass), MIT licence (`static/js/vendor/liquid-glass.LICENSE`). Lightly modified for Folio (maps are cached by size, and refraction switches on only once a map exists); the change is commented in the file.
