"""
analyzer.py — turns raw scan results into understandable insights.

Everything here is simple, transparent rules (no AI). Every conclusion comes
with a plain-language "reason" so the user can see WHY FOLIO thinks so.

The only time this module touches the disk is to READ file contents for
duplicate detection (hashing). It never changes anything.

Try it from a terminal:
    python analyzer.py "C:\\path\\to\\some\\folder"
"""

import hashlib
import os
import re
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, asdict

import scanner
import safety

# =============================================================================
# 1. CATEGORIES
# =============================================================================
# A plain lookup table: extension -> category. Edit it freely: adding a line
# here is all it takes to teach FOLIO a new file type.

CATEGORIES = {
    "Documents":     [".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".pages", ".epub"],
    "Spreadsheets":  [".xls", ".xlsx", ".xlsm", ".ods", ".csv", ".numbers", ".tsv"],
    "Presentations": [".ppt", ".pptx", ".odp", ".key"],
    "Images":        [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".tif", ".tiff",
                      ".svg", ".ico", ".raw", ".psd"],
    "Videos":        [".mp4", ".mov", ".avi", ".mkv", ".wmv", ".webm", ".m4v"],
    "Audio":         [".mp3", ".wav", ".flac", ".aac", ".ogg", ".m4a", ".wma"],
    "Applications":  [".exe", ".msi", ".msix", ".appx", ".bat", ".cmd"],
    "Archives":      [".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso"],
    "Web":  [".html", ".htm", ".mhtml", ".mht"],
}
OTHER = "Other"

# Reverse the table once so each lookup is instant: {".pdf": "Documents", ...}
_EXTENSION_TO_CATEGORY = {ext: cat for cat, exts in CATEGORIES.items() for ext in exts}


def categorize(record: scanner.FileRecord) -> tuple[str, str]:
    """Return (category, reason) for one file."""
    if not record.extension:
        return OTHER, "No file extension, so the type is unknown"
    category = _EXTENSION_TO_CATEGORY.get(record.extension)
    if category:
        return category, f"Extension {record.extension} is listed under {category}"
    return OTHER, f"Extension {record.extension} is not in FOLIO's list of known types"


# =============================================================================
# 2. DUPLICATES (SHA-256)
# =============================================================================
# A hash is a "fingerprint" computed from a file's bytes. Identical bytes give
# an identical fingerprint; change one byte and it is completely different.
#
# Hashing means reading the whole file, which is slow for big files. Three
# filters, cheapest first:
#   1. SIZE: two files can only be identical if they have the same size.
#   2. QUICK fingerprint: only the first and last 64 KB. Different files
#      almost always differ there, so most candidates are ruled out after
#      reading 128 KB instead of, say, two whole 4 GB videos.
#   3. FULL SHA-256, only for files whose quick fingerprints match — so a
#      reported duplicate is still proven byte-for-byte.

CHUNK_SIZE = 1024 * 1024  # read 1 MB at a time, so huge files don't fill memory
QUICK_BYTES = 64 * 1024
READ_THREADS = 8           # files read at the same time (see find_duplicates)


def sha256_of(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:           # "rb" = read-only, binary
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def quick_fingerprint(path: str, size: int) -> tuple[str, bool]:
    """(fingerprint, is_complete). Small files are read whole: then the
    fingerprint IS the full SHA-256 and no second pass is needed."""
    if size <= 2 * QUICK_BYTES:
        return sha256_of(path), True
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        digest.update(handle.read(QUICK_BYTES))
        handle.seek(size - QUICK_BYTES)
        digest.update(handle.read(QUICK_BYTES))
    return digest.hexdigest(), False


def find_duplicates(files, on_progress=None):
    """Return (duplicate_groups, hash_errors).

    Each group: {"sha256", "size", "paths": [...]} with 2+ identical files,
    at least one of them LOOSE. Folio tidies loose files, so the useful
    question is "does this loose file already exist (here or in a subfolder)?".
    Copies that live only inside subfolders — e.g. the thousands of identical
    library files in a software project — are not checked: they would cost
    minutes of reading for no useful answer.
    """
    def checkable(f):
        # Empty files are all "identical" but meaningless as duplicates.
        # Cloud-only files would be downloaded if we read them.
        return f.size > 0 and not f.cloud_only

    loose_sizes = {f.size for f in files if f.is_loose and checkable(f)}
    by_size = defaultdict(list)
    for f in files:
        if checkable(f) and f.size in loose_sizes:
            by_size[f.size].append(f)

    candidates = [group for group in by_size.values() if len(group) > 1]

    errors = []
    done = 0

    # Reading files is mostly WAITING for the disk (and, on Windows, for the
    # antivirus to check each file as it opens). A small pool of threads lets
    # several files wait at once. Results are still collected here, in one
    # place, so the logic is the same as a simple loop.
    def each(items, work):
        nonlocal done
        with ThreadPoolExecutor(max_workers=READ_THREADS) as pool:
            futures = {pool.submit(work, item): item for item in items}
            try:
                for future in as_completed(futures):
                    item = futures[future]
                    try:
                        yield item, future.result()
                    except OSError as error:
                        f = item[0] if isinstance(item, tuple) else item
                        errors.append({"path": f.path, "reason": f"Could not read file ({error.strerror})"})
                    done += 1
                    if on_progress:
                        on_progress(done)        # may raise if the user pressed Stop
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)   # drop queued reads at once
                raise

    # Pass 1: quick fingerprints for every same-size candidate.
    by_quick = defaultdict(list)                   # (size, quick) -> [(file, complete)]
    files_to_check = [f for group in candidates for f in group]
    for f, (quick, complete) in each(files_to_check, lambda f: quick_fingerprint(f.path, f.size)):
        by_quick[(f.size, quick)].append((f, complete))

    # Pass 2: full SHA-256 only where quick fingerprints collide.
    by_hash = defaultdict(list)
    needs_full = []
    for (size, quick), members in by_quick.items():
        if len(members) < 2:
            continue
        for f, complete in members:
            if complete:
                by_hash[(size, quick)].append(f.path)       # small file: already the full hash
            else:
                needs_full.append((f, None))
    for (f, _), digest in each(needs_full, lambda item: sha256_of(item[0].path)):
        by_hash[(f.size, digest)].append(f.path)

    groups = [{"sha256": digest, "size": size, "paths": sorted(paths)}
              for (size, digest), paths in by_hash.items() if len(paths) > 1]
    return groups, errors


# =============================================================================
# 3. LARGE, OLD, SIMILAR NAMES, RELATED DOCUMENTS
# =============================================================================

LARGE_FILE_BYTES = 500 * 1024 * 1024   # 500 MB
OLD_FILE_DAYS = 365

# Words and patterns that usually mean "another version of the same file".
# They are removed from names before comparing them.
_VERSION_NOISE = re.compile(
    r"""(
        \(\d+\)            |   # (1)  (2)
        \bcopy\b           |   # copy, "- Copy"
        \bcopie\b          |   # French Windows: "- Copie"
        \bfinal\b          |
        \bv\d+\b           |   # v2  v10
        \bversion\s*\d+\b  |
        \bdraft\b
    )""",
    re.IGNORECASE | re.VERBOSE,
)


def name_key(name: str) -> str:
    """Simplify a filename so versions of the same file look identical.

    "Invoice_2026 (1).pdf"   -> "invoice 2026"
    "photo_final - Copy.jpg" -> "photo"
    """
    stem = name.rsplit(".", 1)[0] if "." in name[1:] else name
    stem = re.sub(r"[_\-.]+", " ", stem)        # separators become spaces
    stem = _VERSION_NOISE.sub(" ", stem)
    return " ".join(stem.lower().split())      # collapse repeated spaces


def find_similar_names(files):
    """Groups of 2+ files whose names match after removing version noise."""
    groups = defaultdict(list)
    for f in files:
        key = name_key(f.name)
        if key:
            groups[key].append(f.path)
    return [{"key": key, "paths": sorted(paths),
             "reason": f'Names match "{key}" after ignoring copy/version markers'}
            for key, paths in groups.items() if len(paths) > 1]


_DOCUMENT_LIKE = {"Documents", "Spreadsheets", "Presentations"}
_COMMON_WORDS = {"document", "file", "untitled", "new", "scan", "image", "screenshot", "the"}


def find_related_documents(files, categories):
    """Documents of different kinds that share their first meaningful word.

    Example: "invoice_2026.pdf" and "invoice_march.xlsx" -> related by "invoice".
    """
    groups = defaultdict(list)
    for f in files:
        if categories[f.path] not in _DOCUMENT_LIKE:
            continue
        words = re.findall(r"[a-zA-Z]{4,}", name_key(f.name))
        first = next((w for w in words if w not in _COMMON_WORDS), None)
        if first:
            groups[first].append(f)

    related = []
    for word, members in groups.items():
        # Only interesting if the group mixes kinds (e.g. a PDF and a spreadsheet);
        # same-kind versions are already covered by "similar names".
        if len({categories[m.path] for m in members}) > 1:
            related.append({"word": word, "paths": sorted(m.path for m in members),
                            "reason": f'Different document types that all start with "{word}"'})
    return related


# =============================================================================
# PUTTING IT TOGETHER
# =============================================================================

@dataclass
class AnalysisResult:
    root: str
    files: list[dict] = field(default_factory=list)          # scan record + category + tags
    stats: dict = field(default_factory=dict)
    duplicate_groups: list[dict] = field(default_factory=list)
    similar_groups: list[dict] = field(default_factory=list)
    related_groups: list[dict] = field(default_factory=list)
    hash_errors: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)        # from the scanner

    def to_dict(self) -> dict:
        return asdict(self)

    def to_compact(self) -> dict:
        """The same information, packed for sending to the interface.

        A folder like Downloads can hold 100,000+ files; one JSON object per
        file (full path, reason sentence, repeated keys) weighs ~75 MB. Here
        each field is one list ("columns"), folder paths are stored once and
        referenced by number, and yes/no facts are packed into one number of
        bit flags. The page rebuilds the usual objects (static/js/app.js,
        inflateAnalysis). Typically ~10x smaller.
        """
        dirs, dir_index = [], {}
        categories, cat_index = [], {}
        cols = {"name": [], "dir": [], "ext": [], "size": [], "mtime": [], "cat": [], "flags": []}
        for f in self.files:
            rel_dir = os.path.dirname(f["relative_path"])
            if rel_dir not in dir_index:
                dir_index[rel_dir] = len(dirs)
                dirs.append(rel_dir)
            if f["category"] not in cat_index:
                cat_index[f["category"]] = len(categories)
                categories.append(f["category"])
            tags = f["tags"]
            cols["name"].append(f["name"])
            cols["dir"].append(dir_index[rel_dir])
            cols["ext"].append(f["extension"])
            cols["size"].append(f["size"])
            cols["mtime"].append(int(f["modified_ts"]))
            cols["cat"].append(cat_index[f["category"]])
            cols["flags"].append(
                (FLAG_LOOSE if f["is_loose"] else 0) | (FLAG_HIDDEN if f["hidden_or_system"] else 0)
                | (FLAG_CLOUD if f["cloud_only"] else 0) | (FLAG_DUPLICATE if "duplicate" in tags else 0)
                | (FLAG_LARGE if "large" in tags else 0) | (FLAG_OLD if "old" in tags else 0)
                | (FLAG_SIMILAR if "similar" in tags else 0))
        return {"compact": 1, "root": self.root, "stats": self.stats, "dirs": dirs, "categories": categories,
                "files": cols, "duplicate_groups": self.duplicate_groups, "similar_groups": self.similar_groups,
                "related_groups": self.related_groups, "hash_errors": self.hash_errors, "skipped": self.skipped}


# Bit flags used by to_compact (one bit per yes/no fact about a file).
FLAG_LOOSE, FLAG_HIDDEN, FLAG_CLOUD = 1, 2, 4
FLAG_DUPLICATE, FLAG_LARGE, FLAG_OLD, FLAG_SIMILAR = 8, 16, 32, 64


def analyze(scan_result: scanner.ScanResult,
            large_threshold: int = LARGE_FILE_BYTES,
            old_days: int = OLD_FILE_DAYS,
            on_progress=None) -> AnalysisResult:
    files = scan_result.files
    now = time.time()

    categories, reasons = {}, {}
    for f in files:
        categories[f.path], reasons[f.path] = categorize(f)

    duplicates, hash_errors = find_duplicates(files, on_progress)
    similar = find_similar_names(files)
    related = find_related_documents(files, categories)

    duplicate_paths = {p for g in duplicates for p in g["paths"]}
    similar_paths = {p for g in similar for p in g["paths"]}

    # One entry per file: everything the scanner knew, plus the analysis.
    annotated = []
    for f in files:
        tags = []
        if f.path in duplicate_paths:
            tags.append("duplicate")
        if f.size >= large_threshold:
            tags.append("large")
        if now - f.modified_ts > old_days * 86400:
            tags.append("old")
        if f.path in similar_paths:
            tags.append("similar")
        # vars(f) is a cheap shallow copy of the record's fields (all simple
        # values); asdict() deep-copies recursively and is far slower at 100k files.
        annotated.append({**vars(f),
                          "category": categories[f.path],
                          "category_reason": reasons[f.path],
                          "tags": tags})

    # Totals per category: {"Images": {"count": 5, "size": 1234}, ...}
    per_category = defaultdict(lambda: {"count": 0, "size": 0})
    for f in files:
        per_category[categories[f.path]]["count"] += 1
        per_category[categories[f.path]]["size"] += f.size

    # Space wasted by duplicates = every copy except one, per group.
    wasted = sum(g["size"] * (len(g["paths"]) - 1) for g in duplicates)

    stats = {
        "total_files": len(files),
        "total_size": sum(f.size for f in files),
        "loose_files": sum(1 for f in files if f.is_loose),
        "folder_count": scan_result.folder_count,
        "per_category": dict(per_category),
        "duplicate_groups": len(duplicates),
        "duplicate_wasted_bytes": wasted,
        "large_files": sum(1 for a in annotated if "large" in a["tags"]),
        "old_files": sum(1 for a in annotated if "old" in a["tags"]),
        "scan_seconds": scan_result.duration_seconds,
    }

    return AnalysisResult(
        root=scan_result.root, files=annotated, stats=stats,
        duplicate_groups=duplicates, similar_groups=similar, related_groups=related,
        hash_errors=hash_errors, skipped=[asdict(s) for s in scan_result.skipped],
    )


# --- Terminal test --------------------------------------------------------------

if __name__ == "__main__":
    if len(sys.argv) != 2:
        print('Usage: python analyzer.py "C:\\path\\to\\folder"')
        sys.exit(1)
    try:
        result = analyze(scanner.scan(sys.argv[1]))
    except safety.UnsafePathError as error:
        print("Refused:", error)
        sys.exit(1)

    s = result.stats
    root = result.root + "\\"
    short = lambda p: p.replace(root, "")

    print(f"{s['total_files']} files, {scanner._format_size(s['total_size'])}, "
          f"{s['loose_files']} loose\n")
    print("By category:")
    for cat, info in sorted(s["per_category"].items(), key=lambda kv: -kv[1]["count"]):
        print(f"  {cat:<15} {info['count']:>4} files  {scanner._format_size(info['size']):>8}")

    print(f"\nDuplicates ({s['duplicate_groups']} groups, "
          f"{scanner._format_size(s['duplicate_wasted_bytes'])} reclaimable):")
    for g in result.duplicate_groups:
        print("  " + "  ==  ".join(short(p) for p in g["paths"]))

    print("\nSimilar names:")
    for g in result.similar_groups:
        print(f"  [{g['key']}]  " + ", ".join(short(p) for p in g["paths"]))

    print("\nRelated documents:")
    for g in result.related_groups:
        print(f"  [{g['word']}]  " + ", ".join(short(p) for p in g["paths"]))

    print(f"\nOld files ({s['old_files']}):")
    for a in result.files:
        if "old" in a["tags"]:
            print(f"  {short(a['path'])}  (modified {a['modified'][:10]})")

    print("\nUncategorized (Other) — with reasons:")
    for a in result.files:
        if a["category"] == OTHER:
            print(f"  {short(a['path']):<35} {a['category_reason']}")
