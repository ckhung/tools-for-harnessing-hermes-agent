#!/usr/bin/env python3
"""Pretty-print a Hermes agent session export as HTML (ppse = pretty-print
session export).

Usage:  hermes sessions export <id> - | python3 ppse-hermes.py > out.html

Reads one session export from stdin (a single JSON object; multi-object
JSONL also accepted and concatenated), writes HTML to stdout.
Shared assets (ppse-hermes.html template, ppse-hermes.css, ppse-hermes.js)
must sit next to this script; the generated HTML links to them relatively.
"""
import html
import json
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
COLLAPSED_H = 200  # px, must match --collapsed-h in ppse-hermes.css


def ts_str(ts):
    if not ts:
        return "-"
    return datetime.fromtimestamp(ts).astimezone().strftime("%y-%m-%d %H:%M:%S")


def esc(s):
    return html.escape(str(s if s is not None else ""))


def tool_result_text(content):
    """Tool messages carry a JSON blob in content; extract human-readable part."""
    try:
        obj = json.loads(content)
    except (json.JSONDecodeError, TypeError):
        return esc(content)
    if not isinstance(obj, dict):
        return esc(json.dumps(obj, ensure_ascii=False, indent=2))
    parts = []
    for k in ("output", "error", "diff", "result", "data", "stdout", "stderr"):
        v = obj.get(k)
        if v not in (None, ""):
            prefix = "ERROR: " if k == "error" else (f"[{k}] " if k != "output" else "")
            parts.append(prefix + str(v))
    if not parts:
        parts.append(json.dumps(obj, ensure_ascii=False, indent=2))
    return esc("\n".join(parts))


def render_message(m, idx):
    role = m.get("role")
    ts = ts_str(m.get("timestamp"))
    reasoning = m.get("reasoning_content") or m.get("reasoning")
    content = m.get("content") or ""
    flags = []
    if reasoning:
        flags.append("has thinking")
    if m.get("compacted"):
        flags.append("compacted")

    if role == "user":
        css_role, label, blocks = "user", "USER", [f'<div class="dialog">{esc(content)}</div>']
    elif role == "assistant":
        css_role, label = "assistant", "AGENT"
        blocks = []
        if content:
            blocks.append(f'<div class="dialog">{esc(content)}</div>')
        for tc in (m.get("tool_calls") or []):
            fn = tc.get("function") or {}
            blocks.append(f'<pre class="toolcall">$ {esc(fn.get("name"))}({esc(fn.get("arguments"))})</pre>')
        if not blocks:
            blocks.append('<span class="empty">(no content)</span>')
    elif role == "tool":
        css_role = "tool"
        label = f"TOOL: {m.get('tool_name') or '?'}"
        blocks = [f'<pre class="toolout">{tool_result_text(content)}</pre>']
    else:
        css_role, label = "system", (role or "?").upper()
        blocks = [f'<div class="dialog">{esc(content)}</div>']

    reasoning_html = f'<div class="thinking">⚙ thinking\n{esc(reasoning)}</div>' if reasoning else ""
    hint = " · ".join(flags)

    return f"""<div class="turn role-{css_role}" id="m{idx}">
  <div class="meta">
    <div class="ts">{ts}</div>
    <div class="role">{esc(label)}</div>
    <div class="hint">{esc(hint)}<br></div>
  </div>
  <div class="content">
    {reasoning_html}
    {"".join(blocks)}
  </div>
</div>"""


def build_html(session, template):
    msgs = session.get("messages") or []
    turns = "\n".join(render_message(m, i) for i, m in enumerate(msgs))
    started = ts_str(session.get("started_at"))
    ended = ts_str(session.get("ended_at"))
    stats = (f"{session.get('message_count', len(msgs))} msgs · "
             f"in {session.get('input_tokens') or 0:,} tok · "
             f"out {session.get('output_tokens') or 0:,} tok · "
             f"reason {session.get('reasoning_tokens') or 0:,} tok · "
             f"cost ${session.get('estimated_cost_usd') or 0}")
    return (template
            .replace("{{TITLE}}", esc(session.get("title") or "untitled"))
            .replace("{{MODEL}}", esc(session.get("model") or "?"))
            .replace("{{STARTED}}", esc(started))
            .replace("{{ENDED}}", esc(ended))
            .replace("{{STATS}}", esc(stats))
            .replace("{{COLLAPSED_H}}", str(COLLAPSED_H))
            .replace("{{TURNS}}", turns))


def main():
    with open(os.path.join(HERE, "ppse-hermes.html"), encoding="utf-8") as f:
        template = f.read()
    text = sys.stdin.read()
    # Accept either one JSON object (hermes sessions export) or JSONL lines.
    try:
        sessions = [json.loads(text)]
    except json.JSONDecodeError:
        sessions = [json.loads(l) for l in text.splitlines() if l.strip()]
    if not sessions:
        sys.exit("no sessions on stdin")
    sys.stdout.write("".join(build_html(s, template) for s in sessions))


if __name__ == "__main__":
    main()
