#!/usr/bin/env python3
"""
Normalizes the raw KOReader data pulled by pull_kindle.sh into one flat list
of records: highlights/notes from .sdr sidecars, AI "Save" conversations from
the per-book Notebook .md files, and VocabDeck vocabulary cards.

Usage: python3 parse.py
Reads from data/raw/kindle/, writes data/normalized/records.json
"""
import hashlib
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "kindle"
OUT = ROOT / "data" / "normalized" / "records.json"
LUA_TO_JSON = Path(__file__).resolve().parent / "lua_to_json.lua"
DEVICE_ID = "kindle"

# assistant.koplugin has exactly two code paths that write directly into a
# highlight's shared `note` field (confirmed by reading the source, not
# guessed): assistant_viewer.lua's "Add Note" button dumps the chat
# transcript, which assistant_dialog.lua built with a `### ☺ Question` /
# `### ✦ Response` / `__Highlighted text:__` template; assistant_dictdialog.lua
# writes AI dictionary-lookup results with its own template,
# `"... <context> **<word>** <context> ...\n\n<answer>"` (see
# createResultText in that file -- the literal `T("... %1 **%2** %3 ...`
# format string). Both are hardcoded Lua string literals, so matching them is
# a structural check, not a content heuristic -- a user would have to
# deliberately type one to get misclassified.
AI_NOTE_MARKERS = re.compile(
    r"### ☺ Question|### ✦ Response|### ✦ Search|__Highlighted text:__"
    r"|^\.\.\. .*\*\*.*\*\*.*\.\.\.\s*\n"
)

NOTEBOOK_HEADER = re.compile(
    r"^# \[(?P<datetime>[\d\-: ]+)\]"
    r"(?:\s*\(Page (?P<page>\d+) - (?P<percent>[\d.]+)%\))?"
    r"(?:\s*-\s*(?P<chapter>.*))?$"
)


def stable_highlight_id(book_digest, datetime_, page, pos0, pos1):
    """
    Our own deterministic id, modeled on cwasync.koplugin's proven
    stableId() formula (same inputs: book digest + datetime + position) but
    not byte-for-byte identical to it -- that plugin's Lua JSON encoder
    orders/escapes differently than Python's. Good enough to dedupe our own
    re-runs; not meant to be cross-compatible with cwasync's own hash values.
    """
    identity = json.dumps(
        [book_digest, datetime_, page, pos0, pos1], separators=(",", ":")
    )
    return "koreader-" + hashlib.md5(identity.encode("utf-8")).hexdigest()


def load_lua_sidecar(path):
    result = subprocess.run(
        ["lua5.1", str(LUA_TO_JSON), str(path)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(result.stdout)


def classify_note(note_text):
    if not note_text:
        return None
    return "ai_note" if AI_NOTE_MARKERS.search(note_text) else "stock_note"


def extract_highlights_and_notes(sidecar_path):
    data = load_lua_sidecar(sidecar_path)
    doc_props = data.get("doc_props", {})
    book_title = doc_props.get("title") or sidecar_path.parent.stem
    book_authors = doc_props.get("authors", "")
    book_digest = data.get("partial_md5_checksum", "")

    records = []
    for ann in data.get("annotations", []):
        text = ann.get("text")
        note = ann.get("note")
        pos0, pos1 = ann.get("pos0"), ann.get("pos1")
        # Bare reading-position bookmarks (no selection, no note) aren't
        # annotations -- KOReader just logs them; skip.
        if not text and not note:
            continue
        # A pure highlight with no pos0/pos1 range and no note is also just
        # a position marker (KOReader sometimes writes ["text"]="in Start").
        if not note and not (pos0 and pos1):
            continue

        note_kind = classify_note(note)
        created_at = ann.get("datetime")
        updated_at = ann.get("datetime_updated", created_at)

        records.append({
            "source_type": "note" if note else "highlight",
            "note_kind": note_kind,
            "book_title": book_title,
            "book_authors": book_authors,
            "book_digest": book_digest,
            "chapter": ann.get("chapter"),
            "text": text,
            "note_body": note,
            "page": ann.get("page"),
            "pageno": ann.get("pageno"),
            "pos0": pos0,
            "pos1": pos1,
            "color": ann.get("color"),
            "drawer": ann.get("drawer"),
            "created_at": created_at,
            "updated_at": updated_at,
            "device_id": DEVICE_ID,
            "stable_id": stable_highlight_id(book_digest, created_at, ann.get("page"), pos0, pos1),
        })
    return records, book_title, data.get("notebook_file")


def extract_notebook_conversations(notebook_path, book_title, book_digest):
    text = notebook_path.read_text(encoding="utf-8", errors="replace")
    lines = text.split("\n")

    headers = []  # (line_index, match)
    for i, line in enumerate(lines):
        m = NOTEBOOK_HEADER.match(line)
        if m:
            headers.append((i, m))

    records = []
    for idx, (line_no, m) in enumerate(headers):
        end = headers[idx + 1][0] if idx + 1 < len(headers) else len(lines)
        body = "\n".join(lines[line_no + 1:end]).strip()
        if not body:
            continue
        created_at = m.group("datetime")
        records.append({
            "source_type": "ai_conversation",
            "note_kind": "ai_conversation",
            "book_title": book_title,
            "book_digest": book_digest,
            "chapter": m.group("chapter"),
            "text": None,
            "note_body": body,
            "page": m.group("page"),
            "pageno": None,
            "created_at": created_at,
            "updated_at": created_at,
            "device_id": DEVICE_ID,
            "stable_id": "koreader-conv-" + hashlib.md5(
                f"{book_digest}|{created_at}|{line_no}".encode("utf-8")
            ).hexdigest(),
        })
    return records


def extract_vocabdeck():
    records = []
    vocab_dir = RAW / "vocabdeck"
    for db_path in sorted(vocab_dir.glob("*.sqlite3")):
        language = db_path.stem  # e.g. "English", or "vocabdeck" for the legacy/empty db
        if language == "vocabdeck":
            continue  # legacy path, empty on this device
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        try:
            books = {row["id"]: row["title"] for row in conn.execute("SELECT id, title FROM books")}
            for row in conn.execute("SELECT * FROM cards"):
                row = dict(row)
                record = {
                    "source_type": "vocab",
                    "note_kind": "vocab",
                    "book_title": books.get(row["book_id"], "unknown"),
                    "book_digest": None,
                    "chapter": None,
                    "text": row["phrase"],
                    "note_body": None,
                    "page": None,
                    "pageno": None,
                    "created_at": row["created_at"],
                    "updated_at": row["updated_at"],
                    "device_id": DEVICE_ID,
                    "stable_id": f"vocabdeck-{language}-{row['id']}",
                    "language": language,
                }
                # Preserve every raw cards column too (FSRS/review state,
                # ai_status/ai_error, etc) so the index note can show
                # everything VocabDeck actually tracks, not a hand-picked
                # subset -- prefixed to avoid clobbering the keys above.
                record.update({f"card_{k}": v for k, v in row.items()})
                records.append(record)
        finally:
            conn.close()
    return records


def main():
    if not RAW.exists():
        sys.exit(f"No raw data at {RAW} -- run pull_kindle.sh first.")

    all_records = []
    sidecar_paths = sorted(RAW.glob("epubs/books/**/metadata.*.lua"))
    for sidecar_path in sidecar_paths:
        try:
            hl_records, book_title, notebook_file = extract_highlights_and_notes(sidecar_path)
        except subprocess.CalledProcessError as e:
            print(f"WARN: failed to parse {sidecar_path}: {e.stderr}", file=sys.stderr)
            continue
        all_records.extend(hl_records)

        if notebook_file:
            # notebook_file is an on-device absolute path; the file itself
            # was pulled as a sibling of the .sdr dir, so resolve locally.
            local_notebook = sidecar_path.parent.parent / Path(notebook_file).name
            if local_notebook.exists():
                book_digest = hl_records[0]["book_digest"] if hl_records else ""
                all_records.extend(
                    extract_notebook_conversations(local_notebook, book_title, book_digest)
                )

    all_records.extend(extract_vocabdeck())

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(all_records, indent=2, ensure_ascii=False))

    # Summary
    from collections import Counter
    by_type = Counter(r["source_type"] for r in all_records)
    by_kind = Counter(r["note_kind"] for r in all_records if r["note_kind"])
    by_book = Counter(r["book_title"] for r in all_records)

    print(f"Wrote {len(all_records)} records to {OUT}")
    print(f"By source_type: {dict(by_type)}")
    print(f"By note_kind:   {dict(by_kind)}")
    print(f"Top books:      {by_book.most_common(5)}")


if __name__ == "__main__":
    main()
