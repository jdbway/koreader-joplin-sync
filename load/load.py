#!/usr/bin/env python3
"""
Loads data/normalized/records.json into Joplin using the layout Jon settled
on (2026-08-18):

  KOReader (top-level notebook)
    <Book Title>
      AI Chat Log              <- single running note, root of the book folder
      Highlights/
        <one note per highlight/note entry>
        Index                  <- metadata table + links
      Vocabdeck/
        <one note per vocab card>
        Index                  <- metadata table + links

Idempotent: every generated note carries its stable_id in source_url, so
re-running this script updates existing notes in place (see
JoplinClient.upsert_note) instead of duplicating them. Index notes are
always fully regenerated (cheap, and they need to observe every entry's
final id, so they're rebuilt last from what upsert actually returns).
"""
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from joplin_client import JoplinClient

ROOT = Path(__file__).resolve().parent.parent
RECORDS_PATH = ROOT / "data" / "normalized" / "records.json"
TOP_FOLDER = "KOReader"


def human_ts(value):
    """Normalizes the mix of timestamp shapes in records.json: KOReader's
    'YYYY-MM-DD HH:MM:SS' strings, VocabDeck's unix-epoch-second ints, or
    None."""
    if value is None or value == "":
        return "-"
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return str(value)


def md_table(rows):
    """rows: list of (label, value) pairs -> a two-column markdown table,
    skipping blank/None values so notes don't fill up with empty rows."""
    lines = ["| Field | Value |", "| --- | --- |"]
    for label, value in rows:
        if value in (None, "", 0) and label not in ("Review count", "Lapse count"):
            continue
        value = str(value).replace("\n", " ").replace("|", "\\|")
        lines.append(f"| {label} | {value} |")
    return "\n".join(lines)


def highlight_note_body(r):
    parts = []
    if r["text"]:
        parts.append(f"> {r['text']}")
    if r["note_body"]:
        parts.append(r["note_body"])
    parts.append("---\n### Metadata\n" + md_table([
        ("Kind", r["note_kind"] or "highlight"),
        ("Chapter", r["chapter"]),
        ("Page", r["pageno"] or r["page"]),
        ("Color", r["color"]),
        ("Drawer", r["drawer"]),
        ("Created", human_ts(r["created_at"])),
        ("Updated", human_ts(r["updated_at"])),
        ("Device", r["device_id"]),
        ("Stable ID", r["stable_id"]),
    ]))
    return "\n\n".join(parts)


def highlight_note_title(r):
    snippet = (r["text"] or r["note_body"] or "").strip().replace("\n", " ")[:70]
    page = r["pageno"] or r["page"] or "?"
    return f"p.{page} — {snippet}" if snippet else f"p.{page} entry"


def vocab_note_body(r):
    parts = []
    if r["card_sentence"]:
        parts.append(f"> {r['card_sentence']}")
    meaning_bits = []
    if r["card_word_type"]:
        meaning_bits.append(f"*{r['card_word_type']}*")
    if r["card_pronunciation"]:
        meaning_bits.append(f"/{r['card_pronunciation']}/")
    if meaning_bits:
        parts.append(" ".join(meaning_bits))
    if r["card_meaning"]:
        parts.append(r["card_meaning"])
    if r["card_synonym"]:
        parts.append(f"**Synonyms:** {r['card_synonym']}")
    if r["card_ai_memory_helper"]:
        parts.append(f"**Memory helper:** {r['card_ai_memory_helper']}")
    if r["card_user_note"]:
        parts.append(f"**Your note:** {r['card_user_note']}")

    parts.append("---\n### Metadata\n" + md_table([
        ("Source language", r["card_source_language"]),
        ("Book", r["book_title"]),
        ("AI status", r["card_ai_status"]),
        ("AI error", r["card_ai_error"]),
        ("Created", human_ts(r["card_created_at"])),
        ("Updated", human_ts(r["card_updated_at"])),
        ("Due", human_ts(r["card_due"])),
        ("Last review", human_ts(r["card_last_review"])),
        ("Review count", r["card_review_count"]),
        ("Lapse count", r["card_lapse_count"]),
        ("FSRS state", r["card_fsrs_state"]),
        ("FSRS stability", r["card_fsrs_stability"]),
        ("FSRS difficulty", r["card_fsrs_difficulty"]),
        ("Suspended", bool(r["card_suspended"])),
        ("Leech", bool(r["card_leech"])),
        ("Known", bool(r["card_known"])),
        ("Flagged", bool(r["card_flag"])),
        ("Stable ID", r["stable_id"]),
    ]))
    return "\n\n".join(parts)


def ai_chat_log_body(book_records):
    turns = sorted(book_records, key=lambda r: r["created_at"] or "")
    sections = []
    for r in turns:
        page = f" (page {r['page']})" if r["page"] else ""
        chapter = f" — {r['chapter']}" if r["chapter"] else ""
        sections.append(f"## [{r['created_at']}]{page}{chapter}\n\n{r['note_body']}")
    return "\n\n---\n\n".join(sections) if sections else "_No AI conversations logged for this book yet._"


def main():
    records = json.loads(RECORDS_PATH.read_text())
    by_book = defaultdict(list)
    for r in records:
        by_book[r["book_title"]].append(r)

    client = JoplinClient()
    top_id = client.get_or_create_folder(TOP_FOLDER)
    print(f"Top-level folder '{TOP_FOLDER}': {top_id}")

    for book_title, book_records in sorted(by_book.items()):
        print(f"\n=== {book_title} ({len(book_records)} records) ===")
        book_id = client.get_or_create_folder(book_title, parent_id=top_id)

        # AI Chat Log: one running note, directly in the book folder root.
        conv_records = [r for r in book_records if r["source_type"] == "ai_conversation"]
        chat_stable_id = f"ai-chat-log::{book_title}"
        _, action = client.upsert_note(
            chat_stable_id, "AI Chat Log", ai_chat_log_body(conv_records), book_id
        )
        print(f"  AI Chat Log: {action} ({len(conv_records)} turns)")

        # Highlights subfolder
        hl_records = [r for r in book_records if r["source_type"] in ("highlight", "note")]
        if hl_records:
            hl_folder_id = client.get_or_create_folder("Highlights", parent_id=book_id)
            index_rows = []
            for r in sorted(hl_records, key=lambda r: (r["created_at"] or "")):
                title = highlight_note_title(r)
                note_id, action = client.upsert_note(
                    r["stable_id"], title, highlight_note_body(r), hl_folder_id
                )
                index_rows.append((r, note_id))
            print(f"  Highlights: {len(hl_records)} entries")

            index_lines = [
                "| Date | Page | Chapter | Kind | Snippet | Link |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
            for r, note_id in index_rows:
                snippet = (r["text"] or r["note_body"] or "")[:50].replace("\n", " ").replace("|", "\\|")
                index_lines.append(
                    f"| {human_ts(r['created_at'])} | {r['pageno'] or r['page'] or '-'} "
                    f"| {r['chapter'] or '-'} | {r['note_kind'] or 'highlight'} "
                    f"| {snippet} | [Open](:/{note_id}) |"
                )
            client.upsert_note(
                f"highlights-index::{book_title}", "Index", "\n".join(index_lines), hl_folder_id
            )

        # Vocabdeck subfolder
        vocab_records = [r for r in book_records if r["source_type"] == "vocab"]
        if vocab_records:
            vocab_folder_id = client.get_or_create_folder("Vocabdeck", parent_id=book_id)
            index_rows = []
            for r in sorted(vocab_records, key=lambda r: (r["created_at"] or 0)):
                note_id, action = client.upsert_note(
                    r["stable_id"], r["card_phrase"], vocab_note_body(r), vocab_folder_id
                )
                index_rows.append((r, note_id))
            print(f"  Vocabdeck: {len(vocab_records)} entries")

            index_lines = [
                "| Word | Type | Meaning | Reviews | Due | Known | Link |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
            for r, note_id in index_rows:
                meaning = (r["card_meaning"] or "")[:50].replace("\n", " ").replace("|", "\\|")
                index_lines.append(
                    f"| {r['card_phrase']} | {r['card_word_type'] or '-'} | {meaning} "
                    f"| {r['card_review_count']} | {human_ts(r['card_due'])} "
                    f"| {'yes' if r['card_known'] else 'no'} | [Open](:/{note_id}) |"
                )
            client.upsert_note(
                f"vocab-index::{book_title}", "Index", "\n".join(index_lines), vocab_folder_id
            )

    print("\nDone.")


if __name__ == "__main__":
    main()
