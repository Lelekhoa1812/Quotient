"""Motivation vs Logic

Motivation: A partner payload is a projection of the provenance graph. A claim
is published only when its citations resolve, and a brief is withheld while the
job is not ready. Owner strings are not a field the product stores.
Logic: Strip denied keys, verify each citation against span text, drop findings
and synthesis that lack supported ids, force a relative due date to stay null
without an anchor, and downgrade a ready job that still has review items or
uncovered speech spans.
"""

from __future__ import annotations

import re

from quotient.worker.port import ARTIFACT_KEYS

DIMENSIONS = (
    "decision",
    "commitment",
    "temporal",
    "stakeholder",
    "cross_modal",
    "documentary",
    "risk",
    "gap",
    "dependency",
    "question",
)
_PROVIDERS = {"bedrock", "nim", "groq", "openrouter"}
_SPEECH = {"sonic", "fish", "elevenlabs"}


# Bugs vs Fixes
# Bug: A stored meeting with no recorded model family is projected as NIM, so the portal names a provider the analysis never stored.
# Fix: Keep a known family, and leave a missing or unknown value empty.
def _recorded_provider(value):
    return value if value in _PROVIDERS else None


# Bugs vs Fixes
# Bug: A stored meeting records speech_provider, but the projection omits it, so a Fish or ElevenLabs recording cannot name the transcription family that ran.
# Fix: Keep a known speech family, and leave a missing or unknown value empty rather than inventing Fish.
def _recorded_speech(value):
    return value if value in _SPEECH else None


# Bugs vs Fixes
# Bug: A stored meeting records model_overrides, but the projection omits them, so a partner cannot name the models the analysis was asked to use.
# Fix: Keep requested slm and llm model ids, and leave a missing or empty override empty rather than inventing a default model.
def _recorded_overrides(value):
    if not isinstance(value, dict):
        return None
    recorded = {}
    for role in ("slm", "llm"):
        model = value.get(role)
        if isinstance(model, str):
            text = model.strip()
            if text:
                recorded[role] = text[:100]
    return recorded or None

_DENY_KEYS = frozenset(
    {
        "owner",
        "owner_name",
        "owner_string",
        "bedrock_api_key",
        "aws_secret_access_key",
        "aws_access_key_id",
        "aws_session_token",
        "api_key",
        "secret_access_key",
        "prompt_body",
        "system_prompt",
        "object_key",
        "subject",
        "context_names",
    }
)

_SECRET_MARKERS = ("AKIA", "aws_secret_access_key", "BEGIN PRIVATE")


def project_meeting(raw: dict) -> dict:
    meeting_id = str(raw.get("meeting_id") or "")
    cleaned = _strip(raw)
    # Bugs vs Fixes
    # Bug: Identity fusion rewrites span voices onto the kept id, but claim, finding, gap, and digest text still name the merged-away id. The portal then shows Speaker N or a raw spk_ id for a person the meeting already named.
    # Fix: Follow speaker_merges and identity merged lists, and rewrite those leftover ids before anyone reads the graph.
    _remap_merged_voices(cleaned)
    # Bugs vs Fixes
    # Bug: After leftover ids are remapped, claim text still says "Speaker hypothesis spk_4", so a reader who never saw the analysis jargon still sees it.
    # Fix: Drop Speaker and Speaker hypothesis before a remaining voice id. The portal then names the person.
    _drop_speaker_prefix(cleaned)
    spans = [span for span in cleaned.get("spans") or [] if isinstance(span, dict)]
    spans_by_id = {span.get("span_id"): span for span in spans if isinstance(span.get("span_id"), str)}
    published: list[dict] = []
    review_claims: list[dict] = []
    for claim in cleaned.get("claims") or []:
        if not isinstance(claim, dict):
            continue
        view, ok = _claim_view(claim, spans_by_id, meeting_id)
        if ok:
            published.append(view)
        else:
            review_claims.append(view)
    review_by_id = {claim["claim_id"]: claim for claim in review_claims}
    queue_order = [
        claim_id
        for claim_id in cleaned.get("review_queue") or []
        if isinstance(claim_id, str) and claim_id in review_by_id
    ]
    ordered_ids = set(queue_order)
    review_claims = [review_by_id[claim_id] for claim_id in queue_order] + [
        claim for claim in review_claims if claim["claim_id"] not in ordered_ids
    ]
    published_ids = {claim["claim_id"] for claim in published}
    findings = _findings(cleaned.get("findings") or [], published_ids)
    synthesis = _synthesis(cleaned.get("synthesis") or [], findings, published, meeting_id)
    actions = _actions(cleaned.get("actions") or [], spans_by_id)
    disagreements = [item for item in cleaned.get("disagreements") or [] if isinstance(item, dict)]
    omissions = [item for item in cleaned.get("omissions") or [] if isinstance(item, dict)]
    gaps = _gaps(cleaned.get("gaps"), spans_by_id)
    # Bugs vs Fixes
    # Bug: A stored meeting can leave a speech span with no claim, omission, or gap, so Evidence never lists that unchecked line.
    # Fix: After stored gaps are copied, append one leftover gap for each speech span those records do not cover.
    gaps = _with_leftover_speech(gaps, spans, cleaned.get("claims") or [], omissions)
    counts = _counts(review_claims)
    coverage_gap = _coverage_gap(spans, published, omissions)
    stored_status = str(cleaned.get("status") or "queued")
    status = stored_status
    not_evaluated = [name for name in cleaned.get("not_evaluated") or [] if name in DIMENSIONS]
    # Bugs vs Fixes
    # Bug: A stored meeting with screens still publishes cross_modal and documentary as none_in_transcript, so a reader is told the video showed nothing.
    # Fix: When screens exist and a visual dimension has no stored finding, mark it not_evaluated before the dimension rows are built.
    screens = _screens(cleaned.get("screens"))
    if screens:
        seen = {
            raw.get("dimension")
            for raw in cleaned.get("findings") or []
            if isinstance(raw, dict)
        }
        for name in ("cross_modal", "documentary"):
            if name not in seen and name not in not_evaluated:
                not_evaluated.append(name)
    if stored_status == "ready" and (sum(counts.values()) > 0 or coverage_gap or gaps or not_evaluated):
        status = "needs_review"
    withheld = status != "ready"
    dimensions = _dimensions(findings, cleaned.get("findings") or [], not_evaluated)
    # Bugs vs Fixes
    # Bug: read_graph dropped the worker chart tables and the dissent omission
    # records, so a client had to invent both.
    # Fix: Copy charts and synthesis_omissions from the meeting row. This
    # function does not call the chart renderer.
    playback = (
        f"quotient://meetings/{meeting_id}/media"
        if isinstance(raw.get("object_key"), str) and raw.get("object_key")
        else f"meetings/{meeting_id}"
    )
    source = _source_view(cleaned.get("source"))
    if source and source["kind"] == "transcript":
        playback = ""  # a transcript has no recording to play
    release = _release(cleaned.get("prompt_release"))
    identities = _identities(cleaned.get("identities"))
    graph = {
        "meeting_id": meeting_id,
        "status": status,
        "prompt_release": release,
        "playback": playback,
        "spans": [_span_view(span, meeting_id, identities) for span in spans],
        "identities": identities,
        "screens": screens,
        "claims": published + review_claims,
        "findings": findings,
        "synthesis": synthesis,
        "actions": actions,
        "disagreements": disagreements,
        "omissions": omissions,
        "gaps": gaps,
        "dimensions": dimensions,
        "raw_transcript": _raw_transcript(spans, cleaned.get("observations"), screens),
        "visual_notes": _frame_notes(cleaned.get("observations")),
        "charts": _charts(cleaned.get("charts")),
        "digest": _digest(cleaned.get("digest"), spans_by_id, published + review_claims),
        "captions": (
            f"quotient://meetings/{meeting_id}/exports/captions.vtt"
            if any(span.get("kind") == "speech" for span in spans) and not (source and source.get("timings") == "estimated")
            else None
        ),
        "source": source,
        "model_provider": _recorded_provider(raw.get("model_provider")),
        "speech_provider": _recorded_speech(raw.get("speech_provider")),
        "model_overrides": _recorded_overrides(raw.get("model_overrides")),
        # Bugs vs Fixes
        # Bug: get_meeting names recorded context, but the graph omits it, so read_graph and the graph resource cannot name the reference material the analysis was given.
        # Fix: Copy the cleaned context block onto the graph, and leave a missing block empty rather than inventing purpose or items.
        "context": _context_view(raw.get("context"), raw.get("context_names"), raw.get("status")),
        "synthesis_omissions": _omissions(cleaned.get("synthesis_omissions"), "finding_id"),
        "dissent_omissions": _omissions(cleaned.get("synthesis_omissions"), "finding_id"),
    }
    brief_actions = []
    if not withheld:
        brief_actions = [
            action
            for action in actions
            if action.get("acceptance") == "accepted" or _action_claims_published(action, published_ids)
        ]
    brief = {
        "meeting_id": meeting_id,
        "status": status,
        "withheld": withheld,
        "prompt_release": None if withheld else release,
        "playback": playback,
        "dimensions": [] if withheld else dimensions,
        "findings": [] if withheld else findings,
        "synthesis": [] if withheld else synthesis,
        "actions": brief_actions,
        "disagreements": [] if withheld else disagreements,
        "omissions": [] if withheld else omissions,
    }
    return {
        "meeting_id": meeting_id,
        "status": status,
        "stored_status": stored_status,
        "prompt_release": release,
        "artifacts": _artifacts(cleaned.get("artifacts")),
        "review_counts": counts,
        "playback": playback,
        "progress_message": (
            cleaned.get("progress_message")
            if isinstance(cleaned.get("progress_message"), str)
            else ""
        ),
        "withheld": withheld,
        "updated_at": cleaned.get("updated_at") if isinstance(cleaned.get("updated_at"), str) else None,
        "source_name": _source_name(raw.get("object_key")),
        "source": source,
        "model_provider": _recorded_provider(raw.get("model_provider")),
        "speech_provider": _recorded_speech(raw.get("speech_provider")),
        "model_overrides": _recorded_overrides(raw.get("model_overrides")),
        "task_id": _task_id(raw.get("object_key")),
        "context": _context_view(raw.get("context"), raw.get("context_names"), raw.get("status")),
        "failure_message": _safe_failure(cleaned.get("failure_message")),
        "identity": _identity_state(cleaned),
        "graph": graph,
        "brief": brief,
        "review": {
            "meeting_id": meeting_id,
            "status": status,
            "counts": counts,
            "claims": review_claims,
        },
    }


def _source_view(value: object) -> dict | None:
    """What the meeting was made from: a recording (the default, None) or a transcript file."""
    if not isinstance(value, dict) or value.get("kind") != "transcript":
        return None
    def count(key: str) -> int:
        item = value.get(key)
        return item if isinstance(item, int) and not isinstance(item, bool) and item >= 0 else 0
    return {
        "kind": "transcript",
        "format": str(value.get("format") or "text")[:12],
        "timings": value.get("timings") if value.get("timings") in ("exact", "pending") else "estimated",
        "speakers": count("speakers"),
        "words": count("words"),
        "title": value.get("title") if isinstance(value.get("title"), str) else None,
        "truncated": bool(value.get("truncated")),
    }


def summary(projected: dict) -> dict:
    result = {
        "meeting_id": projected["meeting_id"],
        "status": projected["status"],
        "prompt_release": projected["prompt_release"],
        "review_counts": projected["review_counts"],
        "artifacts": projected["artifacts"],
        "playback": projected["playback"],
        "withheld": projected["withheld"],
        "progress_message": projected.get("progress_message", ""),
    }
    if projected.get("updated_at"):
        result["updated_at"] = projected["updated_at"]  # additive: lets a client show real times
    if projected.get("source_name"):
        result["source_name"] = projected["source_name"]  # additive: a readable fallback title
    if projected.get("task_id"):
        result["task_id"] = projected["task_id"]  # additive: lets a client tie its own submission to this meeting
    if projected.get("source"):
        result["source"] = projected["source"]  # additive: transcript meetings have no recording
    result["model_provider"] = _recorded_provider(projected.get("model_provider"))  # additive
    result["speech_provider"] = _recorded_speech(projected.get("speech_provider"))  # additive
    result["model_overrides"] = _recorded_overrides(projected.get("model_overrides"))  # additive
    if projected.get("context"):
        result["context"] = projected["context"]  # additive: what reference material the analysis was given
    frame_notes = (projected.get("graph") or {}).get("visual_notes")
    if frame_notes:
        result["visual_notes"] = frame_notes  # additive: what the picture reading missed or rerouted
    identity = projected.get("identity") or {}
    if identity.get("stale") or identity.get("reindexing") or identity.get("error"):
        # Additive: a name was changed after the analysis ran, or a reindex is running or has just failed.
        result["identity"] = identity
    digest = (projected.get("graph") or {}).get("digest")
    if isinstance(digest, dict):
        # Additive: what a meeting list needs to say what the meeting was and what came out of it.
        result["headline"] = {
            "title": digest.get("title") or "",
            "content_type": digest.get("content_type") or "other",
            "decisions": len(digest.get("decisions") or []),
            "actions": len(digest.get("actions") or []),
            "open_questions": sum(1 for row in digest.get("open_questions") or [] if not row.get("answered")),
            "summary": next((row.get("text") for row in digest.get("summary") or [] if row.get("text")), ""),
        }
    # Additive: only a failed meeting carries its (already sanitised) reason.
    if projected["status"] == "failed" and projected.get("failure_message"):
        result["failure_message"] = projected["failure_message"]
    return result


def page_graph(graph: dict, offset: int, page_size: int) -> tuple[dict, int | None]:
    keys = ("spans", "claims", "findings", "synthesis", "actions", "disagreements", "omissions", "gaps")
    paged = {
        "meeting_id": graph["meeting_id"],
        "status": graph["status"],
        "prompt_release": graph["prompt_release"],
        "playback": graph["playback"],
    }
    if offset == 0:
        paged.update(
            {
                "dimensions": graph["dimensions"],
                "raw_transcript": graph["raw_transcript"],
                "charts": graph.get("charts") or [],
                "synthesis_omissions": graph.get("synthesis_omissions") or [],
                "digest": graph.get("digest"),
                "captions": graph.get("captions"),
                "dissent_omissions": graph.get("dissent_omissions") or [],
                "identities": graph.get("identities") or {},
                "screens": graph.get("screens") or [],
                "source": graph.get("source"),
                "model_provider": _recorded_provider(graph.get("model_provider")),
                "speech_provider": _recorded_speech(graph.get("speech_provider")),
                "model_overrides": _recorded_overrides(graph.get("model_overrides")),
            }
        )
        # Bugs vs Fixes
        # Bug: The first read_graph page names families and overrides, but omits recorded context, so a partner who reads the graph cannot see the purpose, names, or items get_meeting already reports.
        # Fix: Copy the cleaned context block onto the first page, and leave a missing block off that page rather than inventing one.
        if graph.get("context"):
            paged["context"] = graph["context"]
        if graph.get("visual_notes"):
            paged["visual_notes"] = graph["visual_notes"]
    more = False
    for key in keys:
        rows = graph.get(key) or []
        paged[key] = rows[offset : offset + page_size]
        if offset + page_size < len(rows):
            more = True
    next_offset = offset + page_size if more else None
    return paged, next_offset


def _with_leftover_speech(gaps: list[dict], spans: list[dict], claims: list, omissions: list[dict]) -> list[dict]:
    covered = set()
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        if isinstance(claim.get("span_id"), str):
            covered.add(claim["span_id"])
        for citation in claim.get("citations") or []:
            if isinstance(citation, dict) and isinstance(citation.get("span_id"), str):
                covered.add(citation["span_id"])
    covered.update(item.get("span_id") for item in omissions if isinstance(item.get("span_id"), str))
    for gap in gaps:
        covered.update(gap.get("span_ids") or [])
    leftover = [
        span.get("span_id")
        for span in spans
        if span.get("kind") == "speech" and isinstance(span.get("span_id"), str) and span.get("span_id") not in covered
    ]
    if not leftover:
        return gaps
    return [
        *gaps,
        {
            "gap_id": f"gap-{len(gaps) + 1}",
            "span_ids": leftover,
            "reason": "This part of the recording was not checked.",
        },
    ]


def _gaps(value: object, spans_by_id: dict) -> list[dict]:
    if not isinstance(value, list):
        return []
    rows = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            continue
        ids = item.get("span_ids")
        valid_ids = list(dict.fromkeys(span_id for span_id in ids if isinstance(span_id, str) and span_id in spans_by_id)) if isinstance(ids, list) else []
        if valid_ids:
            reason = item.get("reason") if isinstance(item.get("reason"), str) else ""
            # Bugs vs Fixes
            # Bug: A leftover-speech gap stores the worker sentence about claims and omissions, so Evidence shows analysis jargon.
            # Fix: Publish a plain sentence for that leftover reason.
            if reason == "Speech with no claim, omission, or coverage decision":
                reason = "This part of the recording was not checked."
            rows.append({"gap_id": f"gap-{index + 1}", "span_ids": valid_ids, "reason": reason})
    return rows


def _charts(value: object) -> list:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _omissions(value: object, field: str) -> list:
    if not isinstance(value, list):
        return []
    rows = []
    for item in value:
        if isinstance(item, dict) and isinstance(item.get(field), str):
            rows.append({"finding_id": item[field], "reason": item.get("reason") if isinstance(item.get("reason"), str) else ""})
    return rows


def _is_frame_note(row: object) -> bool:
    return isinstance(row, dict) and "-note-frames-" in str(row.get("id") or "")


def _frame_notes(observations: object) -> list[str]:
    # Bugs vs Fixes
    # Bug: The worker records that video frames could not be read, or were read by another service, but no surface shows it.
    # Fix: Name those sentences on the graph, so the portal, MCP, partner graph and brief all carry them.
    rows = observations if isinstance(observations, list) else []
    return [row["statement"] for row in rows if _is_frame_note(row) and isinstance(row.get("statement"), str) and row["statement"]]


def _raw_transcript(spans: list, observations: object, screens: list | None = None) -> dict:
    """Motivation vs Logic

    Motivation: The portal shows the audio string and what the picture showed
    beside the synthesized span text. No model writes this object.
    Logic: Sort each source by start_ms and join the stored strings with newlines.
    Audio is span raw_text. Video is screen titles when screens exist, otherwise
    observation statements. Span text is unused.
    """

    # Bugs vs Fixes
    # Bug: A live Pegasus scan is not started, so a new video meeting stores screens
    # and no observations. raw_transcript.video then stayed empty even though the
    # picture had been read from frames.
    # Fix: Join screen titles when screens exist. Keep observation statements only
    # when no screens are stored.
    picture = screens if isinstance(screens, list) and screens else None
    if picture is not None:
        rows = []
        for screen in picture:
            if not isinstance(screen, dict):
                continue
            title = screen.get("title")
            text = screen.get("text")
            statement = title.strip() if isinstance(title, str) and title.strip() else ""
            if not statement and isinstance(text, str):
                statement = text.strip().split("\n")[0].strip()
            if not statement:
                continue
            rows.append({"statement": statement, "start_ms": screen.get("start_ms")})
        return {"audio": _join_timed(spans, "raw_text"), "video": _join_timed(rows, "statement")}
    # A note about the frame reading is not something that was on screen.
    rows = [row for row in observations if not _is_frame_note(row)] if isinstance(observations, list) else []
    return {"audio": _join_timed(spans, "raw_text"), "video": _join_timed(rows, "statement")}


def _join_timed(rows: list, field: str) -> str:
    pieces: list[tuple[tuple[int, int, int], str]] = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        value = row.get(field)
        if not isinstance(value, str) or value == "":
            continue
        start = row.get("start_ms")
        if isinstance(start, int) and not isinstance(start, bool):
            pieces.append(((0, start, index), value))
        else:
            pieces.append(((1, 0, index), value))
    pieces.sort(key=lambda item: item[0])
    return "\n".join(value for _key, value in pieces)


def _action_claims_published(action: dict, published_ids: set[str]) -> bool:
    claim_ids = action.get("claim_ids") or []
    return bool(claim_ids) and all(item in published_ids for item in claim_ids)


# Motivation vs Logic
# Motivation: "none_in_transcript" must mean the lens looked and found nothing. A
# dimension with no published finding can also be held (findings exist but their
# claims are unconfirmed) or not evaluated (the lens did not complete).
# Logic: state stays "findings" or "none_in_transcript" for existing clients.
# A dimension the lens did not complete is "not_evaluated". A none row also
# carries held_findings, the count of worker findings for that dimension that the
# publish rules kept off the page, so a reader can tell "absent" from "unconfirmed".
def _dimensions(findings: list[dict], raw_findings: list | None = None, not_evaluated: list[str] | None = None) -> list[dict]:
    grouped: dict[str, list[str]] = {name: [] for name in DIMENSIONS}
    for finding in findings:
        grouped[finding["dimension"]].append(finding["finding_id"])
    held: dict[str, int] = {name: 0 for name in DIMENSIONS}
    published = {item["finding_id"] for item in findings}
    for raw in raw_findings or []:
        if not isinstance(raw, dict) or raw.get("dimension") not in held:
            continue
        identifier = raw.get("finding_id") or raw.get("id")
        if identifier not in published:
            held[raw["dimension"]] += 1
    unevaluated = set(not_evaluated or [])
    rows = []
    for name in DIMENSIONS:
        ids = grouped[name]
        if ids:
            rows.append({"dimension": name, "state": "findings", "finding_ids": ids})
        elif name in unevaluated:
            rows.append({"dimension": name, "state": "not_evaluated"})
        else:
            rows.append({"dimension": name, "state": "none_in_transcript", "held_findings": held[name]})
    return rows


def _findings(raw_findings: list, published_ids: set[str]) -> list[dict]:
    kept = []
    for finding in raw_findings:
        if not isinstance(finding, dict):
            continue
        if finding.get("dimension") not in DIMENSIONS:
            continue
        claim_ids = [item for item in finding.get("claim_ids") or [] if isinstance(item, str)]
        if not claim_ids or any(item not in published_ids for item in claim_ids):
            continue
        finding_id = finding.get("finding_id")
        text = finding.get("text")
        if not isinstance(finding_id, str) or not isinstance(text, str) or not text:
            continue
        stance = finding.get("stance")
        if stance not in {"supports", "conflicts", "unknown"}:
            stance = "unknown"
        kept.append(
            {
                "finding_id": finding_id,
                "dimension": finding["dimension"],
                "stance": stance,
                "text": text,
                "claim_ids": claim_ids,
            }
        )
    return kept


def _synthesis(raw_rows: list, findings: list[dict], published: list[dict], meeting_id: str) -> list[dict]:
    finding_claims = {item["finding_id"]: item["claim_ids"] for item in findings}
    claim_times = {}
    for claim in published:
        starts = [
            citation["start_ms"]
            for citation in claim.get("citations") or []
            if isinstance(citation.get("start_ms"), int) and not isinstance(citation.get("start_ms"), bool)
        ]
        if starts and isinstance(claim.get("claim_id"), str):
            claim_times[claim["claim_id"]] = min(starts)
    kept = []
    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        ids = [item for item in row.get("finding_ids") or [] if item in finding_claims]
        text = row.get("text")
        if not ids or not isinstance(text, str) or not text:
            continue
        starts = [
            claim_times[claim_id]
            for finding_id in ids
            for claim_id in finding_claims[finding_id]
            if claim_id in claim_times
        ]
        if not starts:
            continue
        start_ms = min(starts)
        kept.append(
            {
                "sentence_id": row.get("sentence_id"),
                "text": text,
                "finding_ids": ids,
                "playback": f"meetings/{meeting_id}?t={start_ms}",
                "start_ms": start_ms,
            }
        )
    return kept


def _actions(raw_actions: list, spans_by_id: dict) -> list[dict]:
    prepared = []
    for action in raw_actions:
        if not isinstance(action, dict):
            continue
        action_id = action.get("action_id")
        statement = action.get("statement")
        if not isinstance(action_id, str) or not isinstance(statement, str):
            continue
        due_kind = action.get("due_kind")
        if due_kind not in {"absolute", "relative", "none"}:
            due_kind = "none"
        due_date = action.get("due_date") if isinstance(action.get("due_date"), str) else None
        anchor = action.get("anchor_date") if isinstance(action.get("anchor_date"), str) else None
        if due_kind == "relative" and not anchor:
            due_date = None
        if due_kind != "absolute":
            if due_kind != "relative":
                due_date = None
        acceptance = action.get("acceptance")
        if acceptance not in {"proposed", "accepted"}:
            acceptance = "proposed"
        origin = action.get("origin") if action.get("origin") in {"model", "human"} else "model"
        claim_ids = [item for item in action.get("claim_ids") or [] if isinstance(item, str)]
        prepared.append(
            {
                "action_id": action_id,
                "statement": statement,
                "owner_span_id": action.get("owner_span_id") if isinstance(action.get("owner_span_id"), str) else None,
                "owner_display": _owner_display(action.get("owner_span_id"), spans_by_id),
                "agreement_span_id": action.get("agreement_span_id")
                if isinstance(action.get("agreement_span_id"), str)
                else None,
                "due_kind": due_kind,
                "due_surface": action.get("due_surface") if isinstance(action.get("due_surface"), str) else None,
                "due_span_id": action.get("due_span_id") if isinstance(action.get("due_span_id"), str) else None,
                "due_date": due_date,
                "anchor_date": anchor,
                "claim_ids": claim_ids,
                "origin": origin,
                "acceptance": acceptance,
            }
        )
    merged: dict[tuple[str, ...], dict] = {}
    order: list[tuple[str, ...]] = []
    for action in prepared:
        key = tuple(action["claim_ids"])
        if not key:
            key = ("__id__", action["action_id"])
        if key not in merged:
            merged[key] = action
            order.append(key)
            continue
        current = merged[key]
        if current["acceptance"] != "accepted" and action["acceptance"] == "accepted":
            merged[key] = action
    return [merged[key] for key in order]


def _owner_display(span_id: object, spans_by_id: dict) -> str:
    if not isinstance(span_id, str):
        return "not stated"
    span = spans_by_id.get(span_id)
    if not isinstance(span, dict):
        return "not stated"
    text = span.get("text")
    if isinstance(text, str) and text.strip():
        return text
    return "not stated"


def _claim_view(claim: dict, spans_by_id: dict, meeting_id: str) -> tuple[dict, bool]:
    citations = []
    for citation in claim.get("citations") or []:
        view = _citation_view(citation, spans_by_id, meeting_id)
        if view is not None:
            citations.append(view)
    status = claim.get("status")
    holds = status == "supported" and bool(citations) and len(citations) == len(claim.get("citations") or [])
    if not holds:
        if status in {"contradicted", "numeric_failed"}:
            public_status = status
        else:
            public_status = "unresolved"
    else:
        public_status = "supported"
    claim_id = claim.get("claim_id") if isinstance(claim.get("claim_id"), str) else ""
    view = {
        "claim_id": claim_id,
        "kind": claim.get("kind"),
        "status": public_status,
        "text": claim.get("text") if isinstance(claim.get("text"), str) else "",
        "decision_status": claim.get("decision_status"),
        "origin": claim.get("origin") if claim.get("origin") in {"model", "human"} else "model",
        "coarse": bool(claim.get("coarse")),
        "overlap": bool(claim.get("overlap")),
        "citations": citations,
        "confidence": _confidence(claim, public_status, citations),
    }
    return view, holds and bool(claim_id)


_CONFIDENCE = {"confirmed", "likely", "contradicted", "unverified"}


def _confidence(claim: dict, public_status: str, citations: list[dict]) -> str:
    """Confidence tier for display. A tier never outranks what the citations prove:
    without a verified citation a claim is at best unverified."""
    if public_status == "supported":
        return "confirmed"
    if public_status == "contradicted":
        return "contradicted"
    stored = claim.get("confidence")
    if stored not in _CONFIDENCE:
        verdict = claim.get("verdict") if isinstance(claim.get("verdict"), dict) else {}
        labels = {verdict.get("sol"), verdict.get("luna")}
        if "contradicts" in labels or verdict.get("contradiction"):
            stored = "contradicted"
        elif verdict.get("quote_resolved") and "entails" in labels:
            stored = "likely"
        else:
            stored = "unverified"
    if stored == "confirmed":
        stored = "likely"
    if stored == "likely" and not citations:
        return "unverified"
    return stored


def _citation_view(citation: object, spans_by_id: dict, meeting_id: str) -> dict | None:
    if not isinstance(citation, dict):
        return None
    span_id = citation.get("span_id")
    span = spans_by_id.get(span_id)
    if not isinstance(span, dict):
        return None
    if span.get("meeting_id") not in (None, meeting_id):
        return None
    quote = citation.get("quote")
    text = span.get("text")
    if not isinstance(quote, str) or quote == "" or not isinstance(text, str):
        return None
    located = _offsets(citation, quote, text)
    if located is None:
        return None
    char_start, char_end = located
    start_ms = citation.get("start_ms")
    end_ms = citation.get("end_ms")
    span_start = span.get("start_ms")
    span_end = span.get("end_ms")
    if not _ints(start_ms, end_ms, span_start, span_end):
        return None
    if not (span_start <= start_ms <= end_ms <= span_end):
        return None
    relation = citation.get("relation")
    if relation not in {"entails", "contradicts", "mentions"}:
        relation = "mentions"
    return {
        "quote": quote,
        "span_id": span_id,
        "relation": relation,
        "char_start": char_start,
        "char_end": char_end,
        "start_ms": start_ms,
        "end_ms": end_ms,
        "playback": f"meetings/{meeting_id}?t={start_ms}",
    }


def _offsets(citation: dict, quote: str, text: str) -> tuple[int, int] | None:
    start = citation.get("char_start")
    end = citation.get("char_end")
    if _ints(start, end):
        if text[start:end] != quote:
            return None
        return start, end
    found = text.find(quote)
    if found < 0 or text.find(quote, found + 1) != -1:
        return None
    return found, found + len(quote)


_IDENTITY_SOURCES = frozenset({"visual", "audio", "visual+audio", "user"})


def _identities(raw: object) -> dict:
    """Who the analysis decided each voice is: a name, where it came from, and how sure it was. The names a
    person typed are not here; they are on the lines themselves."""
    out: dict[str, dict] = {}
    if not isinstance(raw, dict):
        return out
    for voice, item in raw.items():
        if not isinstance(voice, str) or not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"].strip():
            continue
        confidence = item.get("confidence")
        out[voice[:64]] = {
            "name": item["name"].strip()[:128],
            "source": item.get("source") if item.get("source") in _IDENTITY_SOURCES else "audio",
            "confidence": round(float(confidence), 3) if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else 0.0,
            "conflict": item["conflict"].strip()[:128] if isinstance(item.get("conflict"), str) and item["conflict"].strip() else None,
            "merged": [str(other)[:64] for other in item.get("merged") or [] if isinstance(other, str)][:20],
        }
    return out


def _screens(raw: object) -> list[dict]:
    """What the picture showed, as the worker read it (text copied as shown). Bounded, and typed field by field."""
    rows: list[dict] = []
    if not isinstance(raw, list):
        return rows
    for item in raw[:300]:
        if not isinstance(item, dict) or not _ints(item.get("start_ms")) or not _ints(item.get("end_ms")):
            continue
        rows.append(
            {
                "id": str(item.get("id") or "")[:96],
                "kind": str(item.get("kind") or "other")[:24],
                "title": str(item.get("title") or "")[:200],
                "text": str(item.get("text") or "")[:4000],
                "details": str(item.get("details") or "")[:3000],
                "start_ms": item["start_ms"],
                "end_ms": item["end_ms"],
            }
        )
    return rows


def _identity_state(cleaned: dict) -> dict:
    revision = cleaned.get("identity_revision") if _ints(cleaned.get("identity_revision")) else 0
    analysed = cleaned.get("analysed_identity_revision") if _ints(cleaned.get("analysed_identity_revision")) else 0
    error = cleaned.get("reindex_error")
    return {
        "stale": revision > analysed,
        "reindexing": cleaned.get("reindexing") is True,
        "error": error[:300] if isinstance(error, str) and error else None,
    }


def _span_view(span: dict, meeting_id: str, identities: dict | None = None) -> dict:
    start_ms = span.get("start_ms") if _ints(span.get("start_ms")) else None
    playback = f"meetings/{meeting_id}?t={start_ms}" if isinstance(start_ms, int) else f"meetings/{meeting_id}"
    hypothesis = span.get("speaker_hypothesis_id")
    ident = (identities or {}).get(hypothesis) if isinstance(hypothesis, str) else None
    is_user = bool(span.get("speaker_locked") or (ident and ident.get("source") == "user"))
    speaker_label = span.get("speaker_display") if is_user else span.get("speaker_label")
    return {
        "span_id": span.get("span_id"),
        "meeting_id": meeting_id,
        "kind": span.get("kind"),
        "start_ms": span.get("start_ms"),
        "end_ms": span.get("end_ms"),
        "raw_text": span.get("raw_text") if isinstance(span.get("raw_text"), str) else "",
        "text": span.get("text") if isinstance(span.get("text"), str) else "",
        "coarse": bool(span.get("coarse")),
        "overlap": bool(span.get("overlap")),
        "session_id": span.get("session_id"),
        "speaker_hypothesis_id": hypothesis,
        "speaker_display": span.get("speaker_display"),
        "speaker_label": speaker_label,
        # The name the analysis gave this voice (from the picture or from what was said), never a typed one.
        "speaker_identity": ident.get("name") if (ident and ident.get("source") != "user") else None,
        "playback": playback,
    }


def _coverage_gap(spans: list[dict], published: list[dict], omissions: list[dict]) -> bool:
    covered = set()
    for claim in published:
        for citation in claim.get("citations") or []:
            covered.add(citation.get("span_id"))
    omitted = {item.get("span_id") for item in omissions if item.get("span_id")}
    for span in spans:
        if span.get("kind") != "speech":
            continue
        span_id = span.get("span_id")
        if span_id not in covered and span_id not in omitted:
            return True
    return False


def _counts(review_claims: list[dict]) -> dict[str, int]:
    counts = {name: 0 for name in ("unresolved", "contradicted", "numeric_failed")}
    for claim in review_claims:
        status = claim.get("status")
        if status not in counts:
            status = "unresolved"
        counts[status] += 1
    return counts


def _artifacts(raw: object) -> dict[str, str]:
    source = raw if isinstance(raw, dict) else {}
    result = {}
    for key in ARTIFACT_KEYS:
        value = source.get(key)
        result[key] = value if isinstance(value, str) and value else "pending"
    return result


def _release(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    if not value or len(value) > 128 or "\n" in value or "\r" in value:
        return None
    return value


_LEAKY = ("/Users/", "/home/", "/private/", "/tmp/", "Command [", "Command '[", "Traceback", "RequestId")


_CONTEXT_STATUS = {"pending", "ready", "skipped", "failed"}


# Bugs vs Fixes
# Bug: A stored meeting records context_names, but the projection strips that field, so get_meeting cannot name the proper nouns the analysis was given.
# Fix: Keep cleaned names of at most 64 characters, at most 32 of them, and leave a missing name list empty.
def _recorded_names(value: object) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    names = []
    for item in value:
        if isinstance(item, str):
            text = item.strip()
            if text:
                names.append(text[:64])
        if len(names) >= 32:
            break
    return names


_UNREAD_STOPPED = "Not read: the meeting stopped first."


def _context_view(value: object, names: object = None, stored: object = None) -> dict | None:
    """The person's purpose and each item's name and state; never storage keys or batch ids."""
    recorded = _recorded_names(names)
    if not isinstance(value, dict):
        return {"purpose": None, "items": [], "names": recorded} if recorded else None
    items = []
    for item in value.get("items") or []:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            continue
        status = item.get("status") if item.get("status") in _CONTEXT_STATUS else "pending"
        reason = item.get("reason") if isinstance(item.get("reason"), str) else None
        # Bugs vs Fixes
        # Bug: Cancel or a failure before the context load leaves items "pending", so a stopped meeting says it is still reading them.
        # Fix: Read a pending item of a cancelled or failed meeting as skipped, with the plain reason.
        if status == "pending" and stored in ("cancelled", "failed"):
            status, reason = "skipped", _UNREAD_STOPPED
        chars = item.get("chars")
        items.append({
            "name": item["name"][:160],
            "status": status,
            "reason": reason,
            "chars": chars if isinstance(chars, int) and not isinstance(chars, bool) else None,
            "summary": item.get("summary") if isinstance(item.get("summary"), str) else None,
        })
    purpose = value.get("purpose") if isinstance(value.get("purpose"), str) and value["purpose"].strip() else None
    if not (items or purpose or recorded):
        return None
    block = {"purpose": purpose, "items": items}
    if recorded:
        block["names"] = recorded
    return block


_UPLOAD_TASK = re.compile(r"^uploads/([A-Za-z0-9_-]{1,64})/")


def _task_id(object_key: object) -> str | None:
    """The task that uploaded the recording: the server mints uploads/<task_id>/<name>, so the key names it."""
    match = _UPLOAD_TASK.match(object_key) if isinstance(object_key, str) else None
    return match.group(1) if match else None


def _source_name(object_key: object) -> str | None:
    """The file's own name without folders or extension; never the per-meeting copy's generated name."""
    if not isinstance(object_key, str) or not object_key:
        return None
    stem = object_key.rsplit("/", 1)[-1].rsplit(".", 1)[0].strip()
    if not stem or len(stem) > 80 or stem.lower().endswith("-0"):
        return None
    return stem.replace("_", " ").replace("-", " ").strip() or None


def _safe_failure(value: object) -> str | None:
    if not isinstance(value, str) or not value or len(value) > 200:
        return None
    if any(marker in value for marker in _SECRET_MARKERS):
        return "Meeting failed."
    # Rows written before failures were sanitised can still hold paths or command lines.
    if any(marker in value for marker in _LEAKY):
        return "The analysis could not be completed. Please try again."
    return value


def _strip(value: object) -> object:
    if isinstance(value, dict):
        return {key: _strip(item) for key, item in value.items() if key not in _DENY_KEYS}
    if isinstance(value, list):
        return [_strip(item) for item in value]
    return value


_VOICE_ID = re.compile(r"\bspk_(\d+)\b", re.I)
_VOICE_FIELDS = ("assignee", "asked_by", "decided_by", "speaker", "owner")


def _merge_map(cleaned: dict) -> dict[str, str]:
    merges: dict[str, str] = {}
    raw = cleaned.get("speaker_merges")
    if isinstance(raw, dict):
        for other, keep in raw.items():
            if isinstance(other, str) and isinstance(keep, str) and other and keep and other != keep:
                merges[other] = keep
    identities = cleaned.get("identities")
    if isinstance(identities, dict):
        for keep, item in identities.items():
            if not isinstance(keep, str) or not isinstance(item, dict):
                continue
            for other in item.get("merged") or []:
                if isinstance(other, str) and other and other != keep:
                    merges.setdefault(other, keep)

    def kept(voice: str) -> str:
        seen: set[str] = set()
        while voice in merges and voice not in seen:
            seen.add(voice)
            voice = merges[voice]
        return voice

    return {other: kept(other) for other in list(merges)}


def _rewrite_voice_text(text: str, merges: dict[str, str]) -> str:
    def repl(match: re.Match[str]) -> str:
        kept = merges.get(f"spk_{match.group(1)}")
        if not kept:
            return match.group(0)
        return ("S" + kept[1:]) if match.group(0)[0].isupper() else kept

    return _VOICE_ID.sub(repl, text)


def _remap_voice_tree(value: object, merges: dict[str, str]) -> None:
    if isinstance(value, dict):
        for key, item in list(value.items()):
            if key in _VOICE_FIELDS and isinstance(item, str) and item in merges:
                value[key] = merges[item]
            elif key == "id" and isinstance(item, str) and item in merges:
                value[key] = merges[item]
            elif isinstance(item, str) and (key in _PROSE_KEYS or key == "label"):
                value[key] = _rewrite_voice_text(item, merges)
            else:
                _remap_voice_tree(item, merges)
    elif isinstance(value, list):
        for item in value:
            _remap_voice_tree(item, merges)


def _remap_merged_voices(cleaned: object) -> None:
    if not isinstance(cleaned, dict):
        return
    merges = _merge_map(cleaned)
    if not merges:
        return
    for key in ("claims", "findings", "synthesis", "actions", "disagreements", "digest", "gaps", "omissions", "synthesis_omissions", "charts"):
        _remap_voice_tree(cleaned.get(key), merges)


_SPEAKER_PREFIX = re.compile(r"\bSpeaker(?:\s+hypothesis)?\s+(spk_\d+)\b", re.I)


def _drop_speaker_prefix_tree(value: object) -> None:
    if isinstance(value, dict):
        for key, item in list(value.items()):
            if isinstance(item, str) and (key in _PROSE_KEYS or key == "label"):
                value[key] = _SPEAKER_PREFIX.sub(r"\1", item)
            else:
                _drop_speaker_prefix_tree(item)
    elif isinstance(value, list):
        for item in value:
            _drop_speaker_prefix_tree(item)


def _drop_speaker_prefix(cleaned: object) -> None:
    if not isinstance(cleaned, dict):
        return
    for key in ("claims", "findings", "synthesis", "actions", "disagreements", "digest", "gaps", "omissions", "synthesis_omissions", "charts"):
        _drop_speaker_prefix_tree(cleaned.get(key))


def _ints(*values: object) -> bool:
    return all(isinstance(value, int) and not isinstance(value, bool) for value in values)


_DIGEST_LISTS = (
    "summary", "chapters", "decisions", "actions", "open_questions", "disagreements", "perspectives",
    "key_figures", "risks", "concepts", "speakers",
)


# Commentary about the transcript's own mechanics ("the continuing argument under Speaker 8", "completed in the following
# line labeled Speaker 7") reads as nonsense to someone who never saw the lines. The writer is told not to produce it; this
# drops the clause that does, for meetings analysed before that rule and for any that slip past it.
# The unambiguous marks: the field name "span_ids", an id list written out ("span id: s4"; a tracing or HTML meeting still says "span ID"
# in running prose), and a "line labelled Speaker 3", which is the transcript's own layout.
_LEAK_PLAIN = re.compile(
    r"\bspan_ids?\b|\bspan\s+ids?\s*[:\[(]|\bline\s+labell?ed\s+(?:as\s+)?(?:speaker\s*\d+|spk_\d+)\b|\blabell?ed\s+(?:as\s+)?(?:speaker\s*\d+|spk_\d+)\b",
    re.I,
)
# Positional wording is ordinary English in a lecture about code or a protocol ("in the next line of the loop", "the continuing
# argument over funding"), so it counts as commentary only when the same clause also names a speaker.
_LEAK_POSITION = re.compile(
    r"\b(?:the\s+)?(?:continuing|continued|continuation)\s+(?:argument|statement|remark|point|line)s?\b"
    r"|\b(?:in|on|from|by)\s+the\s+(?:following|next|previous|preceding|prior)\s+(?:line|span|segment|turn)\b",
    re.I,
)
_SPEAKER_NAMED = re.compile(r"\b(?:speaker\s*\d+|spk_\d+)\b", re.I)


def _leaks(text: str, names: tuple = ()) -> bool:
    """Commentary about the transcript itself. Positional wording needs a speaker in the same clause: "Speaker 7", or a name the digest lists."""
    if _LEAK_PLAIN.search(text):
        return True
    if not _LEAK_POSITION.search(text):
        return False
    return bool(_SPEAKER_NAMED.search(text)) or any(re.search(r"\b" + re.escape(name) + r"\b", text, re.I) for name in names)


# A first-person promise: "we will", "i'll". Mirrors the worker, which applies the same rule to new analyses.
_PROMISE = re.compile(r"\b(?:i|we)(?:['’]ll|\s+will|\s+shall|\s+can|\s+am\s+going\s+to|\s+are\s+going\s+to|\s+gonna|['’](?:m|re)\s+(?:gonna|going\s+to))\b(?!['’]t|\s+never\b|\s+not(?!\s+only\b))", re.I)
# A choice somebody describes from the past is background, not something these participants settled.
_HISTORY = re.compile(r"^\s*(?:historically|in the past|back then|years ago)\b[\s,]", re.I)
# The first key present is the row's main text: a chapter whose gist is only commentary keeps its title, a concept its term.
_PROSE_KEYS = ("title", "term", "text", "statement", "position", "task", "question", "risk", "answer", "explanation", "gist", "what", "reason")


def _unleak(value: str, names: tuple = ()) -> str:
    """Remove every clause or sentence that talks about the transcript itself; keep the rest."""
    if not _leaks(value, names):
        return value
    clauses = re.split(r"(?<=[;.!?])\s+", value)
    kept = [clause for clause in clauses if not _leaks(clause, names)]
    text = " ".join(kept).strip().rstrip(";,").strip()
    if text and text[-1] not in ".!?":
        text += "."
    return text if kept else ""


def _unleak_row(row: dict, names: tuple = ()) -> bool:
    """Clean one row in place. False when its main text was nothing but such commentary."""
    main = next((key for key in _PROSE_KEYS if isinstance(row.get(key), str) and row[key].strip()), None)
    for key in _PROSE_KEYS:
        if isinstance(row.get(key), str):
            before = row[key]
            row[key] = _unleak(row[key], names)
            if key == "answer" and before.strip() and not row[key] and row.get("answered") is True:
                # The reply was only commentary: the question stays, and is unanswered rather than "answered" with nothing.
                row.update({"answered": False, "answer": None, "answer_span_id": None, "answer_ms": None})
    positions = row.get("positions")
    if isinstance(positions, list):
        copies = [dict(position) for position in positions if isinstance(position, dict)]
        row["positions"] = [position for position in copies if _unleak_row(position, names)]
        if len(row["positions"]) < 2:
            return False  # one side left is not a disagreement
    return main is None or bool(row.get(main))


_FIGURE_NUMBER = re.compile(
    r"\b(?:\d+(?:\.\d+)?%?|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|"
    r"sixty|seventy|eighty|ninety|hundred|thousand|million)\b",
    re.I,
)


def _alternative_figure(text: str) -> bool:
    """True when the claim offers two quantities as alternatives, such as one question or fifty."""
    folded = f" {text.casefold()} "
    return " or " in folded and len(_FIGURE_NUMBER.findall(text)) >= 2


def _figures_from_claims(figures: list, claims: list, spans_by_id: dict, names: tuple = ()) -> list:
    """Keep stored figures, then list a confirmed figure claim the digest omitted."""
    kept = [row for row in figures if isinstance(row, dict)]
    listed = {row.get("span_id") for row in kept if isinstance(row.get("span_id"), str)}
    for claim in claims:
        if not isinstance(claim, dict) or claim.get("kind") != "figure":
            continue
        # Bugs vs Fixes
        # Bug: The walkaway fill listed likely figure claims and variant ranges, so Overview showed an example count and "one question or fifty" as key figures.
        # Fix: Fill only a confirmed figure claim, and skip a claim whose text offers alternative quantities.
        if claim.get("confidence") != "confirmed":
            continue
        citations = [item for item in claim.get("citations") or [] if isinstance(item, dict)]
        if not citations:
            continue
        citation = citations[0]
        span_id = citation.get("span_id")
        quote = citation.get("quote")
        what = claim.get("text")
        if not isinstance(span_id, str) or span_id in listed or span_id not in spans_by_id:
            continue
        if not isinstance(quote, str) or not quote.strip() or not isinstance(what, str) or not what.strip():
            continue
        if _alternative_figure(what):
            continue
        span = spans_by_id.get(span_id) if isinstance(spans_by_id.get(span_id), dict) else {}
        start_ms = citation.get("start_ms")
        if not _ints(start_ms):
            start_ms = span.get("start_ms") if isinstance(span, dict) else None
        row = {"value": quote.strip(), "what": what.strip(), "span_id": span_id, "start_ms": start_ms}
        if not _unleak_row(row, names):
            continue
        kept.append(row)
        listed.add(span_id)
    kept.sort(key=lambda row: (row.get("start_ms") is None, row.get("start_ms") or 0))
    return kept


def _figure_part(figure: dict) -> str:
    """One figure with its value. A label alone ("startups showing instead of 10") has lost the number it names."""
    what = str(figure.get("what")).strip().rstrip(".")
    value = str(figure.get("value") or "").strip()
    return what if value.casefold() in what.casefold() else f"{value} {what}"


def _summary_from_figures(summary: list, figures: list, claims: list) -> list:
    """Name walkaway figures in the summary when the digest omitted them."""
    rows = [row for row in summary if isinstance(row, dict)]
    # Bugs vs Fixes
    # Bug: The digest prompt asks the summary to name the most important figures, but a stored summary can omit every confirmed walkaway figure, so Overview never states those quantities.
    # Fix: After figures are kept, append one summary sentence from figure labels whose value and label are absent from the summary. Cite those figure spans.
    if not rows or len(rows) >= 6 or not figures:
        return rows
    blob = " ".join(str(row.get("text") or "") for row in rows).casefold()
    missing = []
    for figure in figures:
        if not isinstance(figure, dict):
            continue
        what = figure.get("what")
        value = figure.get("value")
        span_id = figure.get("span_id")
        if not isinstance(what, str) or not what.strip() or not isinstance(span_id, str):
            continue
        if what.casefold() in blob or (isinstance(value, str) and value.strip() and value.casefold() in blob):
            continue
        # A number offered as a guess or an example is not one of the recording's figures to lead with.
        if "(spoken as a guess or example)" in what:
            continue
        missing.append(figure)
    missing = missing[:3]
    if not missing:
        return rows
    claim_ids: list[str] = []
    for figure in missing:
        span_id = figure.get("span_id")
        for claim in claims:
            if not isinstance(claim, dict) or claim.get("kind") != "figure":
                continue
            citations = [item for item in claim.get("citations") or [] if isinstance(item, dict)]
            if not any(item.get("span_id") == span_id for item in citations):
                continue
            claim_id = claim.get("claim_id")
            if isinstance(claim_id, str) and claim_id and claim_id not in claim_ids:
                claim_ids.append(claim_id)
    start_ms = missing[0].get("start_ms")
    rows.append(
        {
            # The same wording the worker writes, so a stored walkaway and a read one match.
            "text": f"Figures mentioned: {'; '.join(_figure_part(figure) for figure in missing)}.",
            "span_ids": [figure["span_id"] for figure in missing],
            "claim_ids": claim_ids,
            "basis": "confirmed",
            "start_ms": start_ms if _ints(start_ms) else None,
        }
    )
    return rows


def _digest(value: object, spans_by_id: dict, claims: list | None = None) -> dict | None:
    """Re-check the worker's grounded digest against this meeting's spans before anyone reads it.

    An item whose citations no longer resolve (for example after a span was removed) is dropped,
    so the API never shows a walkaway item without evidence on this graph.
    """
    if not isinstance(value, dict):
        return None
    known = {span_id for span_id, span in spans_by_id.items() if isinstance(span, dict)}

    def listed(value: object) -> list:
        """A stored field that should be a list; anything else (a damaged row) reads as empty, never as a crash."""
        return value if isinstance(value, list) else []

    def cited(item: dict) -> bool:
        ids = [item.get(key) for key in ("span_id", "asked_span_id", "start_span_id") if item.get(key)]
        ids += listed(item.get("span_ids"))
        for position in listed(item.get("positions")):
            ids += listed(position.get("span_ids")) if isinstance(position, dict) else []
        return bool(ids) and all(isinstance(span_id, str) and span_id in known for span_id in ids)

    out: dict = {
        "content_type": value.get("content_type") if isinstance(value.get("content_type"), str) else "other",
        "title": value.get("title") if isinstance(value.get("title"), str) else "",
    }
    names = tuple(
        row["name"].strip() for row in listed(value.get("speakers")) if isinstance(row, dict) and isinstance(row.get("name"), str) and len(row["name"].strip()) >= 2
    )
    for key in _DIGEST_LISTS:
        rows = value.get(key) if isinstance(value.get(key), list) else []
        out[key] = [row for row in (dict(item) for item in rows if isinstance(item, dict) and cited(item)) if _unleak_row(row, names)]
    # Bugs vs Fixes
    # Bug: A stored digest can omit key figures even when this graph already publishes a confirmed or likely figure claim, so Overview hides quantities Evidence already shows.
    # Fix: After stored figures are rechecked, append a figure for each confirmed figure claim whose span is not already listed.
    out["key_figures"] = _figures_from_claims(out.get("key_figures") or [], claims or [], spans_by_id, names)
    out["summary"] = _summary_from_figures(out.get("summary") or [], out["key_figures"], claims or [])
    for row in out.get("actions") or []:
        cited_spans = [spans_by_id[i] for i in listed(row.get("span_ids")) if isinstance(i, str) and isinstance(spans_by_id.get(i), dict)]
        heard = {sp.get("speaker_hypothesis_id") for sp in cited_spans if sp.get("speaker_hypothesis_id")}
        # Bugs vs Fixes
        # Bug: A stored owner who spoke a cited line stayed named even when several voices
        # were cited and that owner never promised; a unique "i can" match could then
        # name the requester.
        # Fix: Several cited voices keep an owner only when that named voice promised.
        # A missing owner is filled only when one voice spoke and a promise was heard.
        promised_voices = {
            sp.get("speaker_hypothesis_id")
            for sp in cited_spans
            if sp.get("speaker_hypothesis_id") and _PROMISE.search(str(sp.get("text") or sp.get("raw_text") or ""))
        }
        promised = any(_PROMISE.search(str(sp.get("text") or sp.get("raw_text") or "")) for sp in cited_spans)
        assignee = row.get("assignee") if isinstance(row.get("assignee"), str) and row.get("assignee") in heard else None
        if assignee and len(heard) > 1 and assignee not in promised_voices:
            assignee = None
        if assignee is None and len(heard) == 1 and promised:
            assignee = next(iter(heard))
        row["assignee"] = assignee
    out["decisions"] = [row for row in out.get("decisions") or [] if not _HISTORY.match(str(row.get("statement") or ""))]
    for row in out.get("decisions") or []:
        cited_spans = [spans_by_id[i] for i in listed(row.get("span_ids")) if isinstance(i, str) and isinstance(spans_by_id.get(i), dict)]
        heard = {sp.get("speaker_hypothesis_id") for sp in cited_spans if sp.get("speaker_hypothesis_id")}
        # Bugs vs Fixes
        # Bug: A stored decided_by stayed named when several voices spoke the cited lines,
        # including a bystander who did not decide.
        # Fix: Keep decided_by only when one voice spoke the cited lines.
        if len(heard) != 1:
            row["decided_by"] = None
    # A reply citing a line that is no longer on this graph loses the reply, not the question.
    for row in out.get("open_questions") or []:
        reply = row.get("answer_span_id")
        if reply is not None and not (isinstance(reply, str) and reply in known):
            row.update({"answered": False, "answer": None, "answer_span_id": None, "answer_ms": None})
    # Topics stay contiguous after any chapter was dropped: each runs until the next one starts.
    chapters = sorted(
        (row for row in out.get("chapters") or [] if isinstance(row.get("start_ms"), (int, float))),
        key=lambda row: row["start_ms"],
    )
    for current, following in zip(chapters, chapters[1:]):
        if isinstance(current.get("end_ms"), (int, float)) and current["end_ms"] != following["start_ms"]:
            current["end_ms"] = following["start_ms"]  # run until the next topic starts: no gap after a dropped one, no overlap in a stored one
    # And none runs past the last spoken line (a stored digest may round its last topic up to the minute).
    ends = [span.get("end_ms") for span in spans_by_id.values() if isinstance(span, dict) and span.get("kind") == "speech" and isinstance(span.get("end_ms"), (int, float))]
    if chapters and ends:
        last = max(ends)
        for row in chapters:
            if isinstance(row.get("end_ms"), (int, float)):
                row["end_ms"] = min(row["end_ms"], max(last, row["start_ms"]))
    if chapters:
        out["chapters"] = chapters
    outcome = value.get("outcome")
    out["outcome"] = outcome if isinstance(outcome, dict) and cited(outcome) and isinstance(outcome.get("text"), str) else None
    if out["outcome"] is not None:
        out["outcome"] = dict(out["outcome"])
        if not _unleak_row(out["outcome"], names):
            out["outcome"] = None
    diagram = value.get("diagram")
    source = diagram.get("mermaid") if isinstance(diagram, dict) else None
    # Only the two diagram types the contract allows reach a reader, whatever an older stored digest holds.
    allowed = isinstance(source, str) and bool(source.strip()) and source.split(None, 1)[0] in {"flowchart", "graph", "sequenceDiagram"}
    out["diagram"] = diagram if isinstance(diagram, dict) and cited(diagram) and allowed else None
    # Motivation vs Logic
    # Motivation: A screen reading is prose about what was shown. A citation that no longer
    # resolves would let it stand without the line it claims to rest on.
    # Logic: Drop a reading whose cited spans are all gone. Keep one that cited nothing (it rests
    # on the screen). Drop a reading whose wording talks about the transcript's own machinery.
    uses = []
    for item in listed(value.get("screen_uses")):
        if not isinstance(item, dict):
            continue
        screen_id = item.get("id")
        reading = item.get("reading")
        if not isinstance(screen_id, str) or not screen_id.strip() or not isinstance(reading, str) or not reading.strip():
            continue
        if _leaks(reading) or (isinstance(item.get("differs"), str) and _leaks(item["differs"])):
            continue
        original = [span_id for span_id in listed(item.get("span_ids")) if isinstance(span_id, str)]
        kept_ids = [span_id for span_id in original if span_id in known]
        if original and not kept_ids:
            continue
        differs = item.get("differs")
        uses.append({
            "id": screen_id.strip()[:96],
            "reading": reading.strip()[:500],
            "span_ids": kept_ids[:4],
            "differs": differs.strip()[:300] if isinstance(differs, str) and differs.strip() else None,
            "start_ms": item.get("start_ms") if _ints(item.get("start_ms")) else None,
        })
    out["screen_uses"] = uses
    return out
