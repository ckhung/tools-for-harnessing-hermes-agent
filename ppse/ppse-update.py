#!/usr/bin/env python3
"""Update pretty-printed HTML for recently active Hermes sessions.

The session list is human-readable, so this script deliberately parses the
stable table columns emitted by ``hermes sessions list`` rather than relying
on an undocumented sessions database format.
"""
import argparse
import datetime as dt
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
DATE_RE = re.compile(r"^(20)?\d\d-?\d\d-?\d\d$")
SESSION_RE = re.compile(
    r"^(?P<title>.*?)\s{2,}.*?\s{2,}"
    r"(?P<active>(?:just now|yesterday|\d+\s*[mhd] ago|\d{4}-\d{2}-\d{2}))\s+"
    r"(?P<id>\S+)$"
)


def parse_since(value):
    if not DATE_RE.fullmatch(value):
        raise argparse.ArgumentTypeError(
            "date must match (20)?\\d\\d-?\\d\\d-?\\d\\d, for example 2026-11-28"
        )
    digits = value.replace("-", "")
    if len(digits) == 6:
        digits = "20" + digits
    return dt.date(int(digits[:4]), int(digits[4:6]), int(digits[6:]))


def active_date(value, today):
    value = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return dt.date.fromisoformat(value)
    if value == "just now":
        return today
    if value == "yesterday":
        return today - dt.timedelta(days=1)
    match = re.fullmatch(r"(\d+)\s*([mhd]) ago", value)
    if not match:
        return None
    amount, unit = int(match.group(1)), match.group(2)
    delta = {"m": dt.timedelta(minutes=amount),
             "h": dt.timedelta(hours=amount),
             "d": dt.timedelta(days=amount)}[unit]
    return (dt.datetime.now().astimezone() - delta).date()


def session_rows(text, today):
    rows = []
    for line in text.splitlines():
        match = SESSION_RE.match(line)
        if not match:
            continue
        last_active = active_date(match.group("active"), today)
        if last_active is not None:
            rows.append((match.group("title").strip(), last_active, match.group("id")))
    return rows


def safe_filename(title):
    title = re.sub(r"[\\/\x00-\x1f\x7f]", "_", title).strip(" .")
    return title or "untitled"


def latest_generated_date(output):
    files = list(output.glob("*.html"))
    if not files:
        return None
    return max(dt.datetime.fromtimestamp(f.stat().st_mtime).date() for f in files)


def render_session(session_id, destination):
    export = subprocess.Popen(
        ["hermes", "sessions", "export", "--format", "jsonl",
         "--session-id", session_id, "-"],
        stdout=subprocess.PIPE,
        stderr=None,
        text=True,
        encoding="utf-8",
    )
    assert export.stdout is not None
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=destination, prefix=".ppse-", suffix=".tmp", delete=False
    ) as temp:
        temporary = Path(temp.name)
        rendered = subprocess.Popen(
            [sys.executable, str(HERE / "ppse-hermes.py")],
            stdin=export.stdout,
            stdout=temp,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        export.stdout.close()
        render_stderr = rendered.communicate()[1]
    export_status = export.wait()
    if export_status or rendered.returncode:
        temporary.unlink(missing_ok=True)
        detail = render_stderr.strip() or "session export failed"
        raise RuntimeError(f"{session_id}: {detail}")
    return temporary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-s", "--since", type=parse_since,
                        help="process sessions active on or after DATE")
    parser.add_argument("-o", "--output", type=Path, default=Path.cwd(),
                        help="directory for generated HTML (default: current directory)")
    args = parser.parse_args()

    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    threshold = args.since
    if threshold is None:
        # This is intentionally only a date-level approximation: the latest
        # file and other files from that day may be regenerated, while older
        # sessions lacking an HTML file can remain unprocessed.
        threshold = latest_generated_date(output)

    listing = subprocess.run(
        ["hermes", "sessions", "list"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    today = dt.datetime.now().astimezone().date()
    rows = session_rows(listing.stdout, today)
    selected = [row for row in rows if threshold is None or row[1] >= threshold]
    for title, last_active, session_id in reversed(selected):
        destination = output / (safe_filename(title) + ".html")
        temporary = render_session(session_id, output)
        temporary.replace(destination)
        print(f"{last_active.isoformat()} {title} -> {destination}")

    if not selected:
        print("No sessions require updating.")


if __name__ == "__main__":
    main()
