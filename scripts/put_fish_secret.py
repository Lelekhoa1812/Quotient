"""Motivation vs Logic

Motivation: Staging reads Fish Audio keys from the secret axion-meeting-staging/fish, which is created by hand, and
typing keys into a shell leaves them in its history.
Logic: Read FISH_AUDIO_API_KEY_1..9 from .env and hand them to the AWS CLI on standard input, so no key appears in
an argument, a file or the output. Creates the secret, or adds a new version if it exists.

Usage (repo root, signed in to the staging account):
  python3 scripts/put_fish_secret.py
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NAME = "axion-meeting-staging/fish"
REGION = "ap-southeast-2"


def keys() -> list[str]:
    values = {}
    for line in (ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            name, value = line.strip().split("=", 1)
            values[name] = value.strip().strip('"').strip("'")
    found = [values.get(f"FISH_AUDIO_API_KEY_{i}", "") for i in range(1, 10)]
    return [key for key in found if key and key != "replace-me"]


def aws(command: list[str], secret: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["aws", "secretsmanager", *command, "--secret-string", "file:///dev/stdin", "--region", REGION, "--query", "Name", "--output", "text"],
        input=secret, capture_output=True, text=True,
    )


def main() -> None:
    found = keys()
    if not found:
        raise SystemExit("No FISH_AUDIO_API_KEY_1..9 in .env.")
    secret = json.dumps({"keys": found})
    result = aws(["create-secret", "--name", NAME], secret)
    if result.returncode and "ResourceExistsException" in result.stderr:
        result = aws(["put-secret-value", "--secret-id", NAME], secret)
    if result.returncode:
        print(result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "aws failed", file=sys.stderr)
        raise SystemExit(1)
    print(f"{NAME}: stored {len(found)} keys")


if __name__ == "__main__":
    main()
