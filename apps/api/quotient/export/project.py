"""Motivation vs Logic

Motivation: Caption tracks and the text exports are projections of the graph.
Burned video stays on the worker because it needs the source object and ffmpeg.
Logic: This module renders JSON, HTML, CSV, a minimal PDF, a minimal XLSX, and
WebVTT/SRT from an already gated partner view. It does not call a model.
"""

from __future__ import annotations

import csv
import html
import re
import io
import json
import zipfile

from quotient.export.captions import srt, webvtt
from quotient.export.diagram import pdf_figure
from quotient.export.markup import mermaid_script, pdf_pieces, render_markdown

_DIMENSION_TITLE = {
    "decision": "Decisions",
    "commitment": "Commitments",
    "temporal": "Dates and timing",
    "stakeholder": "People and teams",
    "cross_modal": "Audio and video",
    "documentary": "Documents mentioned",
    "risk": "Risks",
    "gap": "Gaps",
    "dependency": "Dependencies",
    "question": "Questions raised",
}

EXPORTS: tuple[tuple[str, str], ...] = (
    ("graph.json", "application/json"),
    ("brief.html", "text/html; charset=utf-8"),
    ("brief.pdf", "application/pdf"),
    ("actions.csv", "text/csv; charset=utf-8"),
    ("actions.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    ("captions.vtt", "text/vtt; charset=utf-8"),
    ("captions.srt", "application/x-subrip"),
    ("burned.mp4", "video/mp4"),
)

LOCAL_EXPORTS = frozenset(name for name, _mime in EXPORTS if name != "burned.mp4")
_TEXT_EXPORTS = frozenset({"graph.json", "brief.html", "actions.csv", "captions.vtt", "captions.srt"})
_ACTION_HEADER = (
    "statement",
    "acceptance",
    "owner_display",
    "due_kind",
    "due_surface",
    "due_date",
    "claim_ids",
)


def mime_for(name: str) -> str | None:
    for export_name, mime in EXPORTS:
        if export_name == name:
            return mime
    return None


def render_local(name: str, projected: dict) -> tuple[str, bytes] | None:
    mime = mime_for(name)
    if mime is None or name not in LOCAL_EXPORTS:
        return None
    if name == "graph.json":
        body = json.dumps(projected["graph"], ensure_ascii=False, indent=2).encode("utf-8")
    elif name == "brief.html":
        digest = projected["graph"].get("digest")
        body = (_digest_html(digest, _voice_names(projected), projected) if isinstance(digest, dict) else _html(_named_brief(projected), projected)).encode("utf-8")
    elif name == "brief.pdf":
        digest = projected["graph"].get("digest")
        body = _pdf(_digest_blocks(digest, _voice_names(projected), projected) if isinstance(digest, dict) else _pdf_blocks(_named_brief(projected), projected))
    elif name == "actions.csv":
        body = _csv(_named_actions(projected)).encode("utf-8")
    elif name == "actions.xlsx":
        body = _xlsx(_named_actions(projected))
    elif name == "captions.vtt":
        body = webvtt(projected["graph"]["spans"]).encode("utf-8")
    elif name == "captions.srt":
        body = srt(projected["graph"]["spans"]).encode("utf-8")
    else:
        return None
    return mime, body


# Motivation vs Logic
# Motivation: The brief resource stays withheld until a meeting is ready (a documented contract
# for MCP clients). The PDF and web-page downloads are for people, and a meeting that is
# "needs review" has confirmed sentences the portal already shows. Downloading an empty
# "withheld" page for those was a dead end.
# Logic: When the brief is withheld but the graph holds confirmed sentences, export those under a
# partial notice stating how many statements were left out. Nothing unconfirmed is added; the
# sentences are the same ones the gate already allowed into the graph. With no sentences the old
# "withheld" page is unchanged.
def _export_brief(projected: dict) -> dict:
    brief = projected["brief"]
    if not brief.get("withheld"):
        return brief
    sentences = [row for row in projected["graph"].get("synthesis") or [] if isinstance(row, dict) and row.get("text")]
    if not sentences:
        return brief
    return {**brief, "withheld": False, "partial": True, "left_out": _left_out(projected), "synthesis": sentences}


def _named_brief(projected: dict) -> dict:
    # Bugs vs Fixes
    # Bug: A brief with no digest dumps synthesis and action text as stored, so a downloaded page still says Spk_4 after the meeting has named that person.
    # Fix: Name those sentences with the same voice map the digest brief uses. The stored graph keeps the machine ids.
    brief = _export_brief(projected)
    names = _voice_names(projected)
    named = dict(brief)
    sentences = []
    for sentence in brief.get("synthesis") or []:
        if not isinstance(sentence, dict):
            continue
        row = dict(sentence)
        text = row.get("text")
        if isinstance(text, str):
            row["text"] = _named(text, names)
        sentences.append(row)
    named["synthesis"] = sentences
    actions = []
    for action in brief.get("actions") or []:
        if not isinstance(action, dict):
            continue
        row = dict(action)
        statement = row.get("statement")
        if isinstance(statement, str):
            row["statement"] = _named(statement, names)
        actions.append(row)
    named["actions"] = actions
    omissions = []
    for omission in brief.get("omissions") or []:
        if not isinstance(omission, dict):
            continue
        row = dict(omission)
        reason = row.get("reason")
        if isinstance(reason, str):
            row["reason"] = _named(reason, names)
        omissions.append(row)
    named["omissions"] = omissions
    return named


def _left_out(projected: dict) -> int:
    # Bugs vs Fixes
    # Bug: The partial notice summed the review queue, so likely statements the Overview still uses were counted as left out.
    # Fix: Count graph claims whose confidence is neither confirmed nor likely, matching Overview and Evidence.
    claims = ((projected.get("graph") or {}).get("claims") or []) if isinstance(projected, dict) else []
    if claims:
        return sum(
            1
            for claim in claims
            if isinstance(claim, dict) and claim.get("confidence") not in {"confirmed", "likely"}
        )
    counts = projected.get("review_counts") or {} if isinstance(projected, dict) else {}
    return sum(int(value or 0) for value in counts.values()) if isinstance(counts, dict) else 0


def _partial_notice(brief: dict) -> str:
    left = int(brief.get("left_out") or 0)
    tail = f" {left} other statements were left out because they could not be confirmed." if left else ""
    # Bugs vs Fixes
    # Bug: A digest brief that includes [likely] items still said it only includes confirmed points.
    # Fix: When the brief carries likely items, say it includes confirmed points and points marked likely.
    lead = (
        "Partial brief. It includes confirmed points and points marked likely."
        if brief.get("likely")
        else "Partial brief. It only includes points that were confirmed against the recording."
    )
    return lead + tail


def _unevaluated_note(projected: dict | None) -> str | None:
    # Bugs vs Fixes
    # Bug: A downloaded brief can list screens and digest points while visual lenses stay unevaluated, and a silent brief reads as if those lenses found nothing.
    # Fix: Name each unevaluated dimension as not analysed, using the portal titles.
    graph = projected.get("graph") if isinstance(projected, dict) else None
    rows = graph.get("dimensions") if isinstance(graph, dict) else None
    frames = [note for note in (graph.get("visual_notes") or [] if isinstance(graph, dict) else []) if isinstance(note, str)]
    if not isinstance(rows, list):
        return " ".join(frames) or None
    names = [
        _DIMENSION_TITLE[row["dimension"]]
        for row in rows
        if isinstance(row, dict) and row.get("state") == "not_evaluated" and row.get("dimension") in _DIMENSION_TITLE
    ]
    if names:
        frames = [f"Not analysed: {', '.join(names)}.", *frames]
    return " ".join(frames) or None


_CONTEXT_LABEL = {"ready": "Used", "pending": "Not read yet", "skipped": "Skipped", "failed": "Couldn't read"}


def _context_lines(projected: dict | None) -> list[str]:
    # Bugs vs Fixes
    # Bug: The Overview names the purpose, names, and reference files the analysis was given, but a downloaded brief is silent, so its reader cannot tell the text was shaped by them.
    # Fix: Name the same recorded context in the brief, with each file's state and the reason it was not used.
    graph = projected.get("graph") if isinstance(projected, dict) else None
    context = graph.get("context") if isinstance(graph, dict) else None
    if not isinstance(context, dict):
        return []
    lines = []
    if context.get("purpose"):
        lines.append(f"The meeting was described as: {context['purpose']}")
    if context.get("names"):
        lines.append(f"The meeting was given these names: {', '.join(context['names'])}")
    for item in context.get("items") or []:
        line = f"{item['name']}: {_CONTEXT_LABEL.get(item.get('status'), 'Not read yet')}"
        reason = item.get("reason") if item.get("status") in ("skipped", "failed") else None
        lines.append(f"{line}, {reason}" if reason else line)
    return ["Context used as reference, not as something said in the meeting.", *lines] if lines else []


def is_text(name: str) -> bool:
    return name in _TEXT_EXPORTS


def _html(brief: dict, projected: dict | None = None) -> str:
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        "<head><meta charset=\"utf-8\"><title>Quotient brief</title>",
        "<style>",
        "body{font:16px/1.5 sans-serif;max-width:42rem;margin:2rem auto;color:#001938;background:#fff;padding:0 1rem}",
        "figure.diagram{margin:1rem 0} svg{max-width:100%;height:auto}",
        "pre{overflow:auto;background:#f4f7fb;padding:.75rem}",
        "h1{font-size:1.6rem;margin:0 0 1.25rem}",
        "p.cite{margin:.25rem 0 1.25rem;font-size:.85rem}",
        "</style></head>",
        "<body>",
        "<h1>Brief</h1>",
    ]
    if brief.get("partial"):
        parts.append(f"<p><strong>{html.escape(_partial_notice(brief))}</strong></p>")
    note = _unevaluated_note(projected)
    if note and not brief.get("withheld"):
        parts.append(f"<p>{html.escape(note)}</p>")
    if brief.get("withheld"):
        parts.append("<p>The brief is withheld. Unpublished claims stay in the review queue.</p>")
        parts.append("</body></html>")
        return "\n".join(parts)
    parts.extend(f"<p>{html.escape(line)}</p>" for line in _context_lines(projected))
    script = False
    for sentence in brief.get("synthesis") or []:
        playback = str(sentence.get("playback") or "")
        fragment, needs_script = render_markdown(str(sentence.get("text") or ""))
        script = script or needs_script
        parts.append(fragment)
        clock = _clock(playback)
        if clock and playback:
            href = html.escape(playback, quote=True)
            parts.append(f'<p class="cite"><a href="{href}">{html.escape(clock)}</a></p>')
    for action in brief.get("actions") or []:
        label = html.escape(str(action.get("acceptance") or "proposed"))
        statement = html.escape(str(action.get("statement") or ""))
        owner = html.escape(str(action.get("owner_display") or "not stated"))
        parts.append(f"<p>{label}: {statement} ({owner})</p>")
    for omission in brief.get("omissions") or []:
        reason = html.escape(str(omission.get("reason") or ""))
        parts.append(f"<p>Left out: {reason}</p>")
    if script:
        parts.append(mermaid_script())
    parts.append("</body></html>")
    return "\n".join(parts)


def _clock(playback: object) -> str | None:
    if not isinstance(playback, str) or "t=" not in playback:
        return None
    digits = playback.split("t=", 1)[1].split("&", 1)[0]
    if not digits.isdigit():
        return None
    seconds = int(digits) // 1000
    return f"At {seconds // 60}:{seconds % 60:02d}"


def _pdf_blocks(brief: dict, projected: dict | None = None) -> list[tuple[str, str]]:
    """Bugs vs Fixes

    Bug: The page led with every empty dimension and a raw playback path, then
    parked the diagram on a following blank page.
    Fix: Title, the sentence in reading order, the figure under that sentence,
    and a clock citation. Empty dimensions stay off the page.
    """

    blocks: list[tuple[str, str]] = [("title", "Brief")]
    if brief.get("partial"):
        blocks.append(("p", _partial_notice(brief)))
        blocks.append(("gap", ""))
    note = _unevaluated_note(projected)
    if note and not brief.get("withheld"):
        blocks.append(("p", note))
        blocks.append(("gap", ""))
    if brief.get("withheld"):
        blocks.append(("p", "The brief is withheld. Unpublished claims stay in the review queue."))
        return blocks
    context = _context_lines(projected)
    if context:
        blocks.extend(("p", line) for line in context)
        blocks.append(("gap", ""))
    for sentence in brief.get("synthesis") or []:
        prose, figures = pdf_pieces(str(sentence.get("text") or ""))
        blocks.extend(prose)
        blocks.extend(("figure", source) for source in figures)
        clock = _clock(sentence.get("playback"))
        if clock:
            blocks.append(("cite", clock))
        blocks.append(("gap", ""))
    actions = [action for action in brief.get("actions") or [] if isinstance(action, dict)]
    if actions:
        blocks.append(("heading", "Actions"))
        for action in actions:
            blocks.append(
                (
                    "p",
                    f"{action.get('acceptance') or 'proposed'}: {action.get('statement') or ''} ({action.get('owner_display') or 'not stated'})",
                )
            )
    for omission in brief.get("omissions") or []:
        if isinstance(omission, dict) and omission.get("reason"):
            blocks.append(("p", f"Left out: {omission.get('reason')}"))
    return blocks


def _pdf_streams(blocks: list[tuple[str, str]]) -> list[bytes]:
    left, right, top, bottom = 54.0, 558.0, 740.0, 64.0
    pages: list[list[str]] = [[]]
    y = top

    def esc(line: str) -> str:
        raw = line.encode("cp1252", "replace").decode("latin-1")
        return raw.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    def new_page() -> None:
        nonlocal y
        pages.append([])
        y = top

    def room(height: float) -> None:
        nonlocal y
        if y - height < bottom:
            new_page()

    def text(line: str, size: float, font: str, gap: float, indent: float = 0.0) -> None:
        nonlocal y
        room(size + gap)
        y -= size
        ink = "0.35 0.42 0.50" if font == "cite" else "0 0.098 0.22"
        face = "F2" if font in {"F2", "title"} else "F1"
        if font == "cite":
            face = "F1"
        pages[-1].append(
            f"BT /{face} {size:.1f} Tf {ink} rg 1 0 0 1 {left + indent:.2f} {y:.2f} Tm ({esc(line)}) Tj ET"
        )
        y -= gap

    def wrap(line: str, width: int) -> list[str]:
        words = line.split()
        if not words:
            return []
        rows: list[str] = []
        current = words[0]
        for word in words[1:]:
            trial = f"{current} {word}"
            if len(trial) > width:
                rows.append(current)
                current = word
            else:
                current = trial
        rows.append(current)
        return rows

    for kind, body in blocks:
        if kind == "gap":
            y -= 8
            continue
        if kind == "figure":
            max_height = y - bottom
            if max_height < 200:
                new_page()
                max_height = y - bottom
            drawn = pdf_figure(body, left=left, right=right, top=y, max_height=min(max_height, 460))
            if drawn is None:
                continue
            ops, used = drawn
            pages[-1].append(ops)
            y -= used + 16
            continue
        if kind == "title":
            text(body, 20, "F2", 8)
            rule = y - 4
            pages[-1].append(f"0.071 0.365 0.910 RG 1.2 w {left:.2f} {rule:.2f} m {right:.2f} {rule:.2f} l S")
            y = rule - 16
            continue
        if kind == "heading":
            text(body, 13, "F2", 8)
            continue
        if kind == "cite":
            text(body, 9, "cite", 10)
            continue
        prefix = "• " if kind == "bullet" else ""
        indent = 14.0 if kind == "bullet" else 0.0
        for row in wrap(prefix + body, 78 if kind == "bullet" else 84):
            text(row, 11, "F1", 4, indent if row.startswith("• ") else 0.0)
        y -= 6
    streams = ["\n".join(ops).encode("latin-1") for ops in pages if ops]
    return streams or [b""]


def _pdf(blocks: list[tuple[str, str]]) -> bytes:
    streams = _pdf_streams(blocks)
    # Bugs vs Fixes
    # Bug: One text object dumped every line until the margin, then each figure
    # was a separate unscaled page.
    # Fix: Object 3 is Helvetica and object 4 is Helvetica-Bold. Each page is a
    # page object plus the content stream built by the flowing layout.
    objects: dict[int, bytes] = {
        3: b"3 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        4: b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >> endobj\n",
    }
    page_ids: list[int] = []
    next_id = 5
    for stream in streams:
        page_id = next_id
        stream_id = next_id + 1
        next_id += 2
        page_ids.append(page_id)
        objects[page_id] = (
            f"{page_id} 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Contents {stream_id} 0 R /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >> endobj\n"
        ).encode("ascii")
        objects[stream_id] = (
            f"{stream_id} 0 obj << /Length {len(stream)} >> stream\n".encode("ascii")
            + stream
            + b"\nendstream\nendobj\n"
        )
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    objects[1] = b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
    objects[2] = (
        f"2 0 obj << /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >> endobj\n"
    ).encode("ascii")
    header = b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    chunks = [header]
    offsets = [0]
    cursor = len(header)
    for number in range(1, max(objects) + 1):
        blob = objects[number]
        offsets.append(cursor)
        chunks.append(blob)
        cursor += len(blob)
    xref_at = cursor
    xref = [b"xref\n", f"0 {len(offsets)}\n".encode("ascii"), b"0000000000 65535 f \n"]
    for offset in offsets[1:]:
        xref.append(f"{offset:010d} 00000 n \n".encode("ascii"))
    trailer = (
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_at}\n%%EOF\n".encode("ascii")
    )
    return b"".join(chunks + xref + [trailer])


def _action_rows(actions: list[dict]) -> list[list[str]]:
    rows = [list(_ACTION_HEADER)]
    for action in actions:
        rows.append(
            [
                str(action.get("statement") or ""),
                str(action.get("acceptance") or ""),
                str(action.get("owner_display") or "not stated"),
                str(action.get("due_kind") or ""),
                str(action.get("due_surface") or ""),
                "" if action.get("due_date") is None else str(action.get("due_date")),
                " ".join(action.get("claim_ids") or []),
            ]
        )
    return rows


# Motivation vs Logic
# Motivation: actions.csv opens in a spreadsheet. A statement the model took from speech that
# begins with = + - @ (or tab/CR) would be run as a formula.
# Logic: Prefix such text cells with an apostrophe so they stay text. Numbers are untouched.
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _csv_cell(value: object) -> object:
    if isinstance(value, str) and value.startswith(_FORMULA_START):
        return "'" + value
    return value


def _csv(actions: list[dict]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerows([[_csv_cell(cell) for cell in row] for row in _action_rows(actions)])
    return buffer.getvalue()


def _xlsx(actions: list[dict]) -> bytes:
    rows = _action_rows(actions)
    sheet_rows = []
    for row_index, row in enumerate(rows, start=1):
        cells = []
        for col_index, value in enumerate(row):
            ref = f"{chr(ord('A') + col_index)}{row_index}"
            cells.append(
                f'<c r="{ref}" t="inlineStr"><is><t>{_xml(value)}</t></is></c>'
            )
        sheet_rows.append(f'<row r="{row_index}">{"".join(cells)}</row>')
    sheet = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(sheet_rows)}</sheetData></worksheet>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="xl/workbook.xml"/>'
        "</Relationships>"
    )
    workbook = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheets><sheet name="Actions" sheetId="1" r:id="rId1"/></sheets></workbook>'
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
        'Target="worksheets/sheet1.xml"/>'
        "</Relationships>"
    )
    blob = io.BytesIO()
    with zipfile.ZipFile(blob, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("xl/workbook.xml", workbook)
        archive.writestr("xl/_rels/workbook.xml.rels", workbook_rels)
        archive.writestr("xl/worksheets/sheet1.xml", sheet)
    return blob.getvalue()


def _xml(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


# Motivation vs Logic
# Motivation: The downloaded brief is what people forward. It should carry the walkaway the portal
# shows (what it was, decisions, actions, open questions, figures, topics), not a sentence list.
# Logic: One block list renders to both PDF and HTML. Every item keeps its time. Items resting on
# "likely" evidence say so. The MCP brief resource is not changed by this.
_KIND = {"meeting": "Meeting", "presentation": "Presentation", "lecture": "Lecture", "discussion": "Discussion", "interview": "Interview"}


def _at(row: dict, key: str = "start_ms") -> str:
    value = row.get(key)
    if not isinstance(value, int):
        return ""
    seconds = value // 1000
    return f" ({seconds // 60}:{seconds % 60:02d})"


def _mark(row: dict) -> str:
    return " [likely]" if row.get("basis") == "likely" else ""


def _digest_has_likely(digest: object) -> bool:
    if not isinstance(digest, dict):
        return False
    for key in ("summary", "decisions", "actions", "concepts", "risks"):
        for row in digest.get(key) or []:
            if isinstance(row, dict) and row.get("basis") == "likely":
                return True
    return False


def _voice_names(projected: dict) -> dict[str, str]:
    """Names a reader should see for voice ids: what the transcript named, overridden by what a person typed."""
    graph = projected.get("graph") if isinstance(projected, dict) else None
    graph = graph if isinstance(graph, dict) else {}
    names: dict[str, str] = {}
    digest = graph.get("digest")
    for row in (digest.get("speakers") if isinstance(digest, dict) else None) or []:
        if isinstance(row, dict) and row.get("id") and row.get("name"):
            names[row["id"]] = f"{row['name']} ({row['role']})" if row.get("role") else str(row["name"])
    for span in graph.get("spans") or []:
        if isinstance(span, dict) and span.get("speaker_hypothesis_id") and span.get("speaker_display"):
            names[span["speaker_hypothesis_id"]] = str(span["speaker_display"])
    identities = graph.get("identities") if isinstance(graph.get("identities"), dict) else {}
    for voice, item in identities.items():
        if not isinstance(voice, str) or not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip():
            continue
        names.setdefault(voice, item["name"].strip())
        for other in item.get("merged") or []:
            if isinstance(other, str) and other:
                names.setdefault(other, item["name"].strip())
    return names


def _speaker(value: object, names: dict[str, str] | None = None) -> str:
    if not isinstance(value, str) or not value:
        return ""
    key = value.lower() if value.lower().startswith("spk_") else value
    if names and key in names:
        return names[key]
    if names and value in names:
        return names[value]
    digits = "".join(ch for ch in key if ch.isdigit())
    return f"Speaker {int(digits) + 1}" if digits and key.startswith("spk_") else value


def _named(value: str, names: dict[str, str] | None = None) -> str:
    # Bugs vs Fixes
    # Bug: Downloaded action lists and brief text keep a voice id, including Spk_8, after the meeting has already named that person.
    # Fix: Replace every voice id with the settled name, or Speaker N when the voice is still unnamed, then drop a leftover Speaker prefix.
    text = re.sub(r"\bspk_(\d+)\b", lambda m: _speaker(f"spk_{m.group(1)}", names), value, flags=re.I)
    labels = {label for label in (names or {}).values() if isinstance(label, str) and label.strip()}
    for label in labels:
        again = re.escape(label)
        text = re.sub(rf"\bSpeaker(?:\s+hypothesis)?\s+{again}(?![\w])", label, text, flags=re.I)
        # One person split across two voices reads once, not as "Maddy and Maddy".
        text = re.sub(rf"\b{again}(?:(?:\s*,\s*(?:and\s+)?|\s+(?:and|&)\s+){again}(?![\w'\u2019-]))+", lambda _: label, text)
    return re.sub(r"\bSpeaker hypothesis (Speaker \d+)\b", r"\1", text, flags=re.I)


def _named_actions(projected: dict) -> list[dict]:
    names = _voice_names(projected)
    graph = projected.get("graph") if isinstance(projected, dict) else None
    actions = (graph.get("actions") if isinstance(graph, dict) else None) or []
    named = []
    for action in actions:
        if not isinstance(action, dict):
            continue
        row = dict(action)
        statement = row.get("statement")
        if isinstance(statement, str):
            row["statement"] = _named(statement, names)
        named.append(row)
    return named


def _digest_partial(projected: dict | None) -> dict | None:
    # Bugs vs Fixes
    # Bug: A needs_review meeting with a digest downloads a brief that looks complete, because only the no-digest path carried the partial notice.
    # Fix: When the projected status is needs_review, put the same partial notice on the digest brief.
    if not isinstance(projected, dict) or projected.get("status") != "needs_review":
        return None
    digest = ((projected.get("graph") or {}).get("digest") or {}) if isinstance(projected.get("graph"), dict) else {}
    return {"partial": True, "left_out": _left_out(projected), "likely": _digest_has_likely(digest)}


def _digest_blocks(digest: dict, names: dict[str, str] | None = None, projected: dict | None = None) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = [("title", str(digest.get("title") or "Brief"))]
    partial = _digest_partial(projected)
    if partial:
        blocks.append(("p", _partial_notice(partial)))
    note = _unevaluated_note(projected)
    if note:
        blocks.append(("p", note))
    kind = _KIND.get(str(digest.get("content_type") or ""))
    if kind:
        blocks.append(("cite", kind))
    blocks.extend(("p", line) for line in _context_lines(projected))
    for row in digest.get("summary") or []:
        blocks.append(("p", f"{row.get('text', '')}{_mark(row)}{_at(row)}"))
    blocks.append(("gap", ""))

    def section(title: str, lines: list[str]) -> None:
        if lines:
            blocks.append(("heading", title))
            blocks.extend(("p", line) for line in lines)
            blocks.append(("gap", ""))

    section("Decisions", [
        f"{str(row.get('status') or 'tentative').capitalize()}: {row.get('statement', '')}"
        f"{' (decided by ' + _speaker(row.get('decided_by'), names) + ')' if row.get('decided_by') else ''}{_mark(row)}{_at(row)}"
        for row in digest.get("decisions") or []
    ])
    section("Action items", [
        f"{'Agreed' if row.get('agreed') else 'Offered' if row.get('offer') else 'Suggested'}: {row.get('task', '')}"
        f"{' (owner ' + _speaker(row.get('assignee'), names) + ')' if row.get('assignee') else ''}"
        f"{' (due ' + str(row.get('due')) + ')' if row.get('due') else ''}{_mark(row)}{_at(row)}"
        for row in digest.get("actions") or []
    ])
    section("Questions raised", [
        f"{'Answered' if row.get('answered') else 'Open'}: {row.get('question', '')}{_at(row)}"
        + (f" Answer: {row.get('answer')}{_at(row, 'answer_ms')}" if row.get("answered") and row.get("answer") else "")
        for row in digest.get("open_questions") or []
    ])
    disputes = []
    for row in digest.get("disagreements") or []:
        sides = "; ".join(
            f"{_speaker(side.get('speaker'), names) or 'A participant'}: {side.get('position', '')}{_at(side)}"
            for side in row.get("positions") or []
        )
        disputes.append(f"{row.get('topic', '')}. {sides}")
    section("Where people disagreed", disputes)
    section("Key figures", [f"{row.get('value', '')}: {row.get('what', '')}{_at(row)}" for row in digest.get("key_figures") or []])
    section("Key ideas", [f"{row.get('term', '')}: {row.get('explanation', '')}{_mark(row)}{_at(row)}" for row in digest.get("concepts") or []])
    section("Risks and concerns", [f"{row.get('risk', '')}{_mark(row)}{_at(row)}" for row in digest.get("risks") or []])
    diagram = digest.get("diagram")
    if isinstance(diagram, dict) and diagram.get("mermaid"):
        blocks.append(("heading", str(diagram.get("title") or "How it fits together")))
        blocks.append(("figure", str(diagram["mermaid"])))
        blocks.append(("gap", ""))
    section("Topics", [f"{_at(row).strip(' ()') or ''} {row.get('title', '')}: {row.get('gist', '')}".strip() for row in digest.get("chapters") or []])
    blocks.append(("cite", "Every point above is tied to the moment in the recording where it was said. [likely] marks points where one of two checks was not certain."))
    return [(kind, _named(text, names)) for kind, text in blocks]


def _digest_html(digest: dict, names: dict[str, str] | None = None, projected: dict | None = None) -> str:
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en">',
        f"<head><meta charset=\"utf-8\"><title>{html.escape(str(digest.get('title') or 'Brief'))}</title>",
        "<style>body{font:16px/1.55 sans-serif;max-width:46rem;margin:2rem auto;color:#001938;background:#fff;padding:0 1rem}"
        "h1{font-size:1.6rem;margin:0 0 .25rem}h2{font-size:1.05rem;margin:1.6rem 0 .4rem;border-bottom:1px solid #d6dde8;padding-bottom:.25rem}"
        "p{margin:.35rem 0}.cite{color:#506079;font-size:.85rem}figure.diagram{margin:1rem 0} svg{max-width:100%;height:auto}</style></head>",
        "<body>",
    ]
    script = False
    for kind, text in _digest_blocks(digest, names, projected):
        if kind == "title":
            parts.append(f"<h1>{html.escape(text)}</h1>")
        elif kind == "heading":
            parts.append(f"<h2>{html.escape(text)}</h2>")
        elif kind == "cite":
            parts.append(f'<p class="cite">{html.escape(text)}</p>')
        elif kind == "figure":
            fragment, needs_script = render_markdown(f"```mermaid\n{text}\n```")
            script = script or needs_script
            parts.append(fragment)
        elif kind == "p":
            parts.append(f"<p>{html.escape(text)}</p>")
    if script:
        parts.append(mermaid_script())
    parts.append("</body></html>")
    return "\n".join(parts)
