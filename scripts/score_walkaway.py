"""Motivation vs Logic

Motivation: docs/next-steps.md scores a walkaway with one blind NVIDIA NIM evaluator per recording, but there was no
script for it, so no two rounds could be run the same way.
Logic: Two calls. The first sees only the transcript and writes its own eight key points and its own action list. The
second sees those plus the walkaway, marks every listed action valid, questionable or wrong, marks which of its own
points and actions the walkaway carries, and scores six dimensions from 1 to 5. Inputs come from
scripts/build_eval_inputs.py.

Usage (repo root, keys in the environment or .env):
  .venv/bin/python scripts/score_walkaway.py EVAL_DIR label [model]
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MODEL = "nvidia/nemotron-3-ultra-550b-a55b"
DIMENSIONS = ("faithfulness", "completeness", "usefulness", "actions", "attribution", "noise")

READ = """You are reading a meeting transcript. Before anyone shows you a summary, write what a good summary must carry.
Return only JSON: {"key_points": [exactly eight short strings, the most important things], "actions": [every follow-up
someone committed to, accepted or was asked to do, one short string each; a maybe, a condition or a statement of need
is not an action]}.

TRANSCRIPT:
"""

JUDGE = """You are scoring a meeting walkaway (summary) against its transcript. Be strict and concrete.
In the walkaway, "(not stated)" means no person was named; it is not an error by itself.
Return only JSON with these keys:
"listed_actions": one object per action in the walkaway's ACTIONS section: {"text", "verdict": "valid"|"questionable"|"wrong", "why"}
"own_actions_carried": one boolean per action in YOUR LIST, in order, true if the walkaway carries it anywhere
"key_points_carried": one boolean per key point in YOUR LIST, in order
"faults": statements in the walkaway the transcript contradicts or does not support, each {"text", "why"}
"scores": {"faithfulness","completeness","usefulness","actions","attribution","noise"}, integers 1 to 5, 5 best (noise 5 = no padding)
"why": one sentence per score
"""


def keys() -> list[str]:
    env = dict(os.environ)
    dotenv = ROOT / ".env"
    if dotenv.is_file():
        for line in dotenv.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, value = line.strip().split("=", 1)
                env.setdefault(name, value.strip().strip('"').strip("'"))
    return [env[f"NVIDIA_NIM_API_KEY_{i}"] for i in range(1, 10) if env.get(f"NVIDIA_NIM_API_KEY_{i}")]


def ask(model: str, prompt: str) -> dict:
    last = "no key"
    for attempt, key in enumerate(keys() * 2):
        body = {"model": model, "temperature": 0, "max_tokens": 16000, "messages": [{"role": "user", "content": prompt}]}
        request = urllib.request.Request(URL, data=json.dumps(body).encode(),
                                         headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=900) as response:
                text = json.load(response)["choices"][0]["message"].get("content") or ""
            text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
            return json.loads(text[text.index("{"): text.rindex("}") + 1])
        except urllib.error.HTTPError as error:
            last = f"HTTP {error.code}"
        except (OSError, ValueError, KeyError) as error:
            last = type(error).__name__
        print(f"attempt {attempt + 1} failed: {last}", file=sys.stderr, flush=True)
        time.sleep(min(60, 5 * (attempt + 1)))
    raise SystemExit(f"the evaluator did not answer: {last}")


def main(argv: list[str]) -> None:
    if len(argv) < 2:
        raise SystemExit(__doc__)
    folder, label = Path(argv[0]), argv[1]
    model = argv[2] if len(argv) > 2 else MODEL
    transcript = (folder / f"{label}_transcript.txt").read_text(encoding="utf-8")
    walkaway = (folder / f"{label}_walkaway.txt").read_text(encoding="utf-8")
    own = ask(model, READ + transcript)
    verdict = ask(model, f"{JUDGE}\nYOUR LIST:\n{json.dumps(own, ensure_ascii=False)}\n\nTRANSCRIPT:\n{transcript}\n\nWALKAWAY:\n{walkaway}")
    (folder / f"{label}_score.json").write_text(json.dumps({"model": model, "own": own, "verdict": verdict}, indent=2, ensure_ascii=False), encoding="utf-8")
    listed = [row.get("verdict") for row in verdict.get("listed_actions") or []]
    carried = verdict.get("own_actions_carried") or []
    points = verdict.get("key_points_carried") or []
    scores = verdict.get("scores") or {}
    print(f"{label} ({model})")
    print("  " + ", ".join(f"{name} {scores.get(name)}" for name in DIMENSIONS))
    print(f"  actions listed {len(listed)}: valid {listed.count('valid')}, questionable {listed.count('questionable')}, wrong {listed.count('wrong')}")
    print(f"  evaluator actions {len(own.get('actions') or [])}, carried {sum(map(bool, carried))}; key points carried {sum(map(bool, points))} of 8")
    print(f"  faults {len(verdict.get('faults') or [])}")


if __name__ == "__main__":
    main(sys.argv[1:])
