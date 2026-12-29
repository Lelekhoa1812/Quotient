# Motivation vs Logic
# Motivation: A walkaway lists decisions, actions, figures and risks; the most important ones should
# come first. A thesis test (27 live calls) found Jev's score questions rank meeting statements well
# (top-5 5/5, Spearman 0.93, stable on repeat) at about 0.3 s per batch. It was not reliable as a
# yes/no gate, so it is used here only to order, never to include or exclude.
# Logic: One score question per item ("how important is this for someone who did not attend"),
# batched in one request per section, then a stable sort by score. Any failure (no key, HTTP error,
# missing answers) keeps the original order. Only each item's own short text and the recording's
# title are sent; transcript text is not.

from __future__ import annotations

import inspect

from errors import AnalysisCancelled
from jev.client import MODEL, Client, JevFailed

CRITERIA = [
    "Not important for someone who missed this",
    "Minor detail",
    "Useful to know",
    "Important to know",
    "Essential: someone who missed this must know it",
]
QUESTION = "How important is this point for someone who did not attend and needs to act on the outcome?"
_SECTIONS = {"decisions": "statement", "actions": "task", "key_figures": "what", "risks": "risk"}


def rank_digest(digest: dict | None, *, client=None, env=None, should_stop=None) -> dict | None:
    # Bugs vs Fixes
    # Bug: A cancelled walkaway rank is treated as a Jev miss, so the quality loop still keeps the original digest order.
    # Fix: Let AnalysisCancelled leave the rank unchanged.
    if not isinstance(digest, dict):
        return digest
    if client is None:
        client = Client.from_env(env)
    if client is None:
        return digest
    state = f"Recording: {digest.get('title') or 'untitled'}. Rank points by importance to a reader who was not there."
    for section, field in _SECTIONS.items():
        rows = digest.get(section) or []
        if len(rows) < 3:
            continue
        if should_stop is not None and should_stop():
            raise AnalysisCancelled()
        try:
            digest[section] = _ordered(client, state, rows, field, should_stop)
        except AnalysisCancelled:
            raise
        except (JevFailed, KeyError, TypeError, ValueError):
            continue
    # Bugs vs Fixes
    # Bug: Cancel can land after a walkaway is ranked, and that digest is still returned.
    # Fix: Stop before the ranked digest leaves rank_digest() if the meeting is already cancelled.
    if should_stop is not None and should_stop():
        raise AnalysisCancelled()
    return digest


def _ordered(client, state: str, rows: list[dict], field: str, should_stop=None) -> list[dict]:
    questions = {}
    for index, row in enumerate(rows):
        text = str(row.get(field) or "")
        if section_value := row.get("value"):
            text = f"{section_value}: {text}"
        questions[f"i{index}"] = {
            "type": "score",
            "instructions": {"id": f"i{index}", "proposition": text[:400], "quote": "", "question": QUESTION},
            "criteria": CRITERIA,
        }
    payload = {"model": MODEL, "state": state, "questions": questions}
    if should_stop is None:
        data = client.evaluate(payload)
    else:
        evaluate = client.evaluate
        try:
            params = inspect.signature(evaluate).parameters
        except (TypeError, ValueError):
            params = {}
        if "should_stop" in params or any(item.kind == inspect.Parameter.VAR_KEYWORD for item in params.values()):
            data = evaluate(payload, should_stop=should_stop)
        elif should_stop():
            raise AnalysisCancelled()
        else:
            data = evaluate(payload)
    answers = data.get("answers") if isinstance(data, dict) else None
    if not isinstance(answers, dict):
        raise JevFailed(0)
    scores = {}
    for key in questions:
        answer = answers.get(key)
        if not isinstance(answer, dict) or not isinstance(answer.get("score"), (int, float)):
            raise JevFailed(0)
        scores[key] = float(answer["score"])
    order = sorted(range(len(rows)), key=lambda index: (-scores[f"i{index}"], index))
    # Bugs vs Fixes
    # Bug: Cancel can land after a walkaway section is ordered, and those rows are still returned.
    # Fix: Stop before the ordered rows leave _ordered() if the meeting is already cancelled.
    if should_stop is not None and should_stop():
        raise AnalysisCancelled()
    return [rows[index] for index in order]
