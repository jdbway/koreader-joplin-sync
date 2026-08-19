#!/bin/bash
# Pulls KOReader annotation sources from the Kindle down to data/raw/kindle/.
# Only sidecar/notebook/db files are copied, never the book bodies themselves.
set -euo pipefail

HOST="root@kindle"
REMOTE_KOREADER="/mnt/base-us/koreader"
LOCAL_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/data/raw/kindle"

mkdir -p "$LOCAL_ROOT/epubs/books" "$LOCAL_ROOT/vocabdeck"

# No rsync on-device (busybox userland) -- stream a tar over the ssh pipe instead.
echo "Pulling sidecars (.sdr) + notebook (.epub.md) files..."
ssh "$HOST" "
  cd '$REMOTE_KOREADER' &&
  find epubs/books -type f \( -path '*.sdr/*' -o -name '*.epub.md' \) > /tmp/koreader_filelist.txt &&
  tar cf - -T /tmp/koreader_filelist.txt
" | tar xf - -C "$LOCAL_ROOT"

echo "Pulling VocabDeck per-language databases (whole dir, incl. -wal/-shm)..."
ssh "$HOST" "cd '$REMOTE_KOREADER' && tar cf - vocabdeck" | tar xf - -C "$LOCAL_ROOT"

echo "Done. Pulled into $LOCAL_ROOT"
find "$LOCAL_ROOT" -name "metadata.*.lua" | wc -l | xargs echo "sidecar files:"
find "$LOCAL_ROOT" -name "*.epub.md" | wc -l | xargs echo "notebook files:"
find "$LOCAL_ROOT/vocabdeck" -name "*.sqlite3" | wc -l | xargs echo "vocabdeck dbs:"
