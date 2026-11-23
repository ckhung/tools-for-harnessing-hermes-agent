#!/usr/bin/env python3
"""
erase_credentials.py --  find (and optionally scrub) secrets inside $HERMES_HOME/state.db.

Usage:
    Suppose you have a credential file "secret.txt" lines of secret strings
    each quoted in double quotes on a separate line like this:

    "ToP SeCreT"
    "#.!4!5("
    
    Then you can pipe this:
        credentials.jsonl < secret.txt
    to each of the next two commands
        python3 erase_credentials.py                 # dry-run: show every hit with context
        python3 erase_credentials.py --scrub '!@#$'  # rewrite: replace each secret with '!@#$'
        echo '"!@#$"' | python3 erase_credentials.py # verify that the new string has replaced each occurrence of the secrets
    Note: not suitable for redacting case-insensitive strings such as names.

Every TEXT column of every user-data table is scanned:
  messages.content / api_content / reasoning / reasoning_content / ...
  sessions.system_prompt / title / ...
  messages_fts_data (the FTS5 index retains the secret too!)
  system_prompts.prompt

Design notes
  * PRAGMA secure_delete=ON so scrubbed values are zeroed in freed pages,
    not just left in slack space; then VACUUM to rebuild/compact.
  * Replacement changes TEXT length — that is fine for plain SQLite text
    columns, but NOT for FTS5 shadow tables (blob framing). We never
    hand-edit _data/_idx; instead we rebuild the FTS index via
    INSERT INTO messages_fts(messages_fts) VALUES('rebuild').
  * Backs up the DB to <state.db>.bak-<ts> before any write.
"""

import argparse
import json
import os
import sqlite3
import sys
import time

DB_PATH = os.path.join(os.environ.get("HERMES_HOME", os.path.expanduser("~/.hermes")), "state.db")
CONTEXT = 20

# Tables that are safe to UPDATE directly (plain TEXT columns).
# FTS5 shadow tables are excluded; the FTS index is rebuilt instead.
SKIP_TABLES = {"messages_fts", "messages_fts_data", "messages_fts_idx",
               "messages_fts_docsize", "messages_fts_config",
               "messages_fts_trigram", "messages_fts_trigram_data",
               "messages_fts_trigram_idx", "messages_fts_trigram_docsize",
               "messages_fts_trigram_config", "messages_fts_trigram_src",
               "messages_fts_src", "schema_version", "state_meta"}

fts_table = "messages_fts"  # verified below

def read_targets():
    """Read stdin, one double-quoted JSON string per line -> list of secrets."""
    targets = []
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            targets.append(json.loads(line))
        except json.JSONDecodeError as e:
            sys.exit(f"stdin line is not a quoted JSON string: {line!r} ({e})")
    return targets


def text_columns(conn):
    """Yield (table, column) for every TEXT column in user tables."""
    for (table,) in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"):
        if table in SKIP_TABLES or table.startswith("sqlite_"):
            continue
        for row in conn.execute(f'PRAGMA table_info("{table}")'):
            if row[2].upper() == "TEXT":
                yield table, row[1]


def decode_value(value):
    """If the column stores JSON (e.g. reasoning_details = [{"type":...,"text":...}]),
    decode it so \\\\uXXXX escapes don't eat the context window."""
    v = value.strip()
    if v[:1] in ("[", "{", '"'):
        try:
            j = json.loads(v)
        except (json.JSONDecodeError, ValueError):
            return value
        if isinstance(j, str):
            return j
        texts = []
        if isinstance(j, list):
            for item in j:
                if isinstance(item, dict) and isinstance(item.get("text"), str):
                    texts.append(item["text"])
                elif isinstance(item, str):
                    texts.append(item)
        elif isinstance(j, dict) and isinstance(j.get("text"), str):
            texts.append(j["text"])
        if texts:
            return "\n".join(texts)
    return value


def show_context(value, secret):
    """Print secret plus up to 20 chars of context on each side."""
    out, start = [], 0
    while True:
        i = value.find(secret, start)
        if i < 0:
            break
        out.append(value[max(0, i - CONTEXT): i] +
                   "[" + secret + "]" +
                   value[i + len(secret): i + len(secret) + CONTEXT])
        start = i + len(secret)
    return out


def scan_or_scrub(conn, targets, scrub):
    total_hits = 0
    for table, col in text_columns(conn):
        # intck: only rows actually containing one of the targets
        like = " OR ".join([f'"{col}" LIKE ? ESCAPE "\\"' for _ in targets])
        params = ["%" + t.replace("\\", "\\\\").replace("%", "\\%")
                  .replace("_", "\\_") + "%" for t in targets]
        try:
            rows = conn.execute(
                f'SELECT rowid, "{col}" FROM "{table}" WHERE {like}', params
            ).fetchall()
        except sqlite3.Error as e:
            print(f"skip {table}.{col}: {e}", file=sys.stderr)
            continue
        for rowid, value in rows:
            if value is None:
                continue
            value = decode_value(value)
            for secret in targets:
                snippets = show_context(value, secret)
                for s in snippets:
                    print(f"{table}.{col}[{rowid}]: {s}")
                    total_hits += 1
            if scrub:
                newval = value
                for secret in targets:
                    newval = newval.replace(secret, scrub)
                conn.execute(f'UPDATE "{table}" SET "{col}"=? WHERE rowid=?', (newval, rowid))
    if scrub:
        conn.commit()
        # Rebuild FTS index (it stores raw tokens of the old secret).
        try:
            conn.execute(f"INSERT INTO {fts_table}({fts_table}) VALUES('rebuild')")
            conn.commit()
            conn.execute("VACUUM")   # compact + zero freed pages
        except sqlite3.Error as e:
            print(f"FTS rebuild/backup error: {e}", file=sys.stderr)
    return total_hits


def main():
    ap = argparse.ArgumentParser(
        description="Read json style quoted strings (one one each line) from stdin, locate (and optionally scrub) them inside state.db.")
    ap.add_argument("--scrub", metavar="REPLACEMENT", default=None,
        help="replace every occurrence of each secret with "
             "REPLACEMENT, rebuild FTS, VACUUM. "
             "Omit for dry-run (read-only).")
    args = ap.parse_args()

    if not os.path.exists(DB_PATH):
        sys.exit(f"state.db not found at {DB_PATH}")

    targets = read_targets()
    if not targets:
        sys.exit("no targets on stdin")

    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA secure_delete=ON")

    if args.scrub is not None:
        bak = f"{DB_PATH}.bak-{int(time.time())}"
        with open(DB_PATH, "rb") as src, open(bak, "wb") as dst:
            dst.write(src.read())
        print(f"backup written to {bak}", file=sys.stderr)

    hits = scan_or_scrub(conn, targets, args.scrub)
    conn.close()
    print(f"\n{hits} hit(s) {'scrubbed with ' + repr(args.scrub) if args.scrub else 'found (dry-run)'}",
          file=sys.stderr)


if __name__ == "__main__":
    main()
