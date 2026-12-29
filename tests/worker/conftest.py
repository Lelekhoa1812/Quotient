import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "apps" / "worker"))

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "contracts"


def registry():
    from registry.load import Registry

    return Registry(FIXTURES)


import pytest


@pytest.fixture(autouse=True)
def free_provider_keys(monkeypatch):
    # Motivation vs Logic
    # Motivation: Submit now defaults to NIM and Fish Audio, and those families are refused when no key is set.
    # Logic: Give worker tests dummy keys so a meeting can be recorded without calling a live provider.
    monkeypatch.setenv("NVIDIA_NIM_API_KEY_1", "nvapi-test")
    monkeypatch.setenv("FISH_AUDIO_API_KEY_1", "fish-test")
    from bedrock import nim

    nim.reset_keys_for_tests()
    yield
    nim.reset_keys_for_tests()


def dimensions():
    from registry.ids import LENS_ORDER

    return {name: "none_in_transcript" for name in LENS_ORDER}
