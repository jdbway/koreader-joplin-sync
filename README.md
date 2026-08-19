# koreader-joplin-sync

An ETL pipeline that pulls KOReader annotation data — highlights, notes,
AI-generated content, and VocabDeck vocabulary cards — off a real device and
loads it into Joplin as browsable, idempotently-updated notes. Built to
replace the stock KOReader → Joplin exporter, which creates a brand-new note
on every re-export instead of updating in place.

## Why this exists

KOReader's annotation ecosystem isn't one data source — it's at least five,
each with different storage and semantics:

1. **Highlights** — selected text + position, in the book's
   `.sdr/metadata.<ext>.lua` sidecar.
2. **Stock notes** — plain text attached to a highlight, same sidecar, same
   field as #3.
3. **AI "Add to Note" content** (from `assistant.koplugin`) — merged into
   the *same* note field as #2, indistinguishable at the schema level.
4. **AI "Save" conversations** — logged separately per-book, not attached to
   any highlight.
5. **VocabDeck vocabulary cards** — a completely separate SQLite database,
   unrelated to the sidecar entirely.

None of this is documented anywhere as a single reference — the shapes
below were confirmed against real data pulled off a Kindle Paperwhite 5,
not inferred from docs.

## Relevant to third-party sync tools

The two pieces most likely useful outside this project's own Joplin target:

### Distinguishing a stock note from an AI-written one (assistant.koplugin)

Both live in the exact same `note` field on a highlight — there's no
separate flag. But `assistant.koplugin` has exactly two code paths that
write directly into that field, each with its own hardcoded template:

- `assistant_viewer.lua`'s "Add Note" button dumps the chat transcript,
  which `assistant_dialog.lua` built with a fixed
  `### ☺ Question` / `### ✦ Response` / `__Highlighted text:__` template.
- `assistant_dictdialog.lua` writes AI dictionary-lookup results with a
  *different* template: `"... <context> **<word>** <context> ...\n\n<answer>"`.

Both are literal string constants in the plugin's own source (confirmed by
reading the write sites, `a.note = result` / `a.note = note_text` —
`assistant_featuredialog.lua`, for custom prompts, never writes to `.note`
directly, only ever reaches it via the viewer path above). So detecting
either template is a structural check, not a content heuristic — a user
would have to deliberately type one to get misclassified. See
`AI_NOTE_MARKERS` in `extract/parse.py`.

### VocabDeck's real schema

Easy to get wrong on a first pass (I did) — `koreader/settings/
vocabulary_builder.sqlite3` looks like the obvious place to check, but that
belongs to KOReader's older, separate built-in "Vocabulary Builder" plugin
and has no AI enrichment. VocabDeck (`vocabdeck.koplugin`) keeps its own
**per-language** database at `koreader/vocabdeck/<Language>.sqlite3`. Its
`cards` table already holds the full enrichment — `phrase`, `sentence`,
`pronunciation`, `meaning`, `synonym`, `word_type`, `ai_memory_helper`,
`ai_status`, plus full FSRS spaced-repetition state (`due`, `fsrs_state`,
`fsrs_stability`, `fsrs_difficulty`, `review_count`, `lapse_count`,
`suspended`, `known`, `leech`) and a `book_id` FK. See
`extract_vocabdeck()` in `extract/parse.py`.

## Pipeline

```
extract/pull_kindle.sh   tars .sdr sidecars, notebook .md files, and
                          vocabdeck/*.sqlite3 off the device over SSH
                          (no rsync on-device -- busybox userland --
                          so it streams through the ssh pipe instead)

extract/lua_to_json.lua  loads a sidecar with the real lua5.1
                          interpreter and serializes it to JSON, so
                          parsing can't diverge from how KOReader
                          itself reads the file back (handles the
                          literal-newline/backslash-continuation
                          strings that show up in AI note bodies)

extract/parse.py         normalizes everything -- sidecars, notebook
                          logs, VocabDeck -- into one flat
                          data/normalized/records.json

load/joplin_client.py    Joplin Data API wrapper; upserts by stashing
                          a stable_id in each note's source_url field,
                          so re-runs update in place instead of
                          duplicating

load/load.py             builds the Joplin layout: a notebook per
                          book, an AI Chat Log note, and Highlights/
                          Vocabdeck subfolders each with one note per
                          entry plus an Index note (metadata table +
                          links)
```

## Status

Verified end-to-end against a real Joplin Desktop instance on 3
already-annotated books. Not yet run against a full library. `data/` is
gitignored — it holds real pulled device/personal reading data, not
committed here.
