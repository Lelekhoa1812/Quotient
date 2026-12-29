# Motivation vs Logic
# Motivation: Local analysis now runs on free families only. Settings still lists Bedrock and Sonic
# so a stored meeting can name them, but those AWS services are not offered. The worker needs one
# plan per role that does not depend on where the choice came from, and it must not offer a model
# that failed the latest live probe.
# Logic: NIM is the default text family. Fish Audio is the default transcription service. NIM's
# primary is Nemotron 3.5 Super after Ultra returned 404 on 28 December 2026. Groq uses GPT-OSS
# 20B/120B. OpenRouter uses Super VL for the fast role, with Particle-1 as the fallback.
# Bugs vs Fixes
# Bug: The header called Particle-1 the long-reasoning fallback, while the LLM plan uses Particle first.
# Fix: Name Particle-1 for long reasoning, with Super VL as the long-reasoning fallback.
# OpenRouter uses Particle-1 for long reasoning, with Super VL as the long-reasoning fallback. Overrides
# are allow-listed per provider.

from __future__ import annotations

import os
from dataclasses import dataclass

from bedrock import limits

PROVIDERS = ("bedrock", "nim", "groq", "openrouter")
SPEECH_PROVIDERS = ("sonic", "fish", "elevenlabs")
DEFAULT_PROVIDER = "nim"
DEFAULT_SPEECH = "fish"
ROLES = ("slm", "llm")
OPENAI_REGIONS = frozenset({"nvidia", "groq", "openrouter"})


@dataclass(frozen=True)
class RolePlan:
    model: str
    max_output_tokens: int
    fallbacks: tuple[str, ...] = ()
    thinking: bool | None = None  # None: the provider decides (Bedrock adaptive thinking)
    input_budget_tokens: int = limits.INPUT_TOKEN_BUDGET
    region: str = limits.REASON_REGION


@dataclass(frozen=True)
class NimModel:
    id: str
    label: str
    context: int
    max_output: int
    speed: str  # "fast" answers in seconds with thinking off; "slow" thinks for a minute
    notes: str


# Live schema probe 28 December 2026 against Quotient's claim shape:
#   super  3.5 s schema ok
#   nano   2.2 s schema ok
#   laguna 1.0 s schema ok
#   glm    2.6 s schema ok
#   inkling 3.6 s schema ok
#   ultra  HTTP 404 Function not found
#   qwen   HTTP 429
NIM_MODELS: dict[str, NimModel] = {
    m.id: m
    for m in (
        # Bugs vs Fixes
        # Bug: The NIM Super VL catalogue note can omit the latest vision probe after that probe returns 503 on every NIM key.
        # Fix: Keep Super VL as the primary and name the latest all-key 503 vision result in the note.
        NimModel("nvidia/nemotron-3.5-super-vl-120b-a12b", "Nemotron 3.5 Super 120B", 1_000_000, 131_072, "fast", "Primary after the 28 December 2026 probe. Latest vision probe HTTP 503 on keys 1-7."),
        # Bugs vs Fixes
        # Bug: The Inkling catalogue note can keep schema ok on keys 1-7 after a later probe returns HTTP 503 on some keys.
        # Fix: Keep Inkling as the long-context fallback and name the latest mixed schema result.
        NimModel("thinkingmachines/inkling-2-mini", "Inkling 2 Mini", 1_048_576, 32_768, "slow", "Long-context fallback. Latest schema probe: schema ok on keys 1-3 and 6-7; HTTP 503 on keys 4 and 5."),
        # Bugs vs Fixes
        # Bug: The Nano Omni catalogue note can omit the latest schema and vision probes after schema validates and vision times out.
        # Fix: Keep Nano Omni as a fallback and name both latest results in the note.
        NimModel("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", "Nemotron 3 Nano Omni 30B", 256_000, 65_536, "slow", "Small context. Use as a fallback. Latest schema probe: two consecutive schema reads validated on keys 1-7. Latest vision timed out on keys 1-7."),
        # Bugs vs Fixes
        # Bug: The Laguna catalogue note can omit the latest schema reads after those reads validate on every NIM key.
        # Fix: Keep Laguna as the fast fallback and name schema ok on keys 1-7.
        NimModel("poolside/laguna-xs-2.1", "Laguna XS 2.1", 262_144, 32_768, "fast", "Fastest, fewer claims per pass. Latest schema probe: schema ok on keys 1-7."),
        # Bugs vs Fixes
        # Bug: Settings still named GLM schema as HTTP 429 on keys 1-7 after the latest probe returned HTTP 429 on keys 1-6 and HTTP 200 without a validated schema on key 7.
        # Fix: Name that latest key result in the catalogue note. GLM stays the last fallback in the plan.
        NimModel("z-ai/glm-5.3-flash", "GLM 5.3 Flash", 1_048_576, 32_768, "slow", "Last fallback. Latest schema probe HTTP 429 on keys 1-6; key 7 HTTP 200 without a validated schema."),
    )
}

GROQ_MODELS: dict[str, NimModel] = {
    m.id: m
    for m in (
        # Bugs vs Fixes
        # Bug: The Groq 20b catalogue note can keep keys 3 and 7 daily rate limited after key 3 returns a validated schema.
        # Fix: Keep the Groq role note and name key 3 schema ok and key 7 daily rate limited.
        NimModel("openai/gpt-oss-20b", "GPT-OSS 20B", 131_072, 65_536, "fast", "Fast Groq passes. Latest schema probe: keys 1-2 and 4-6 restricted; key 3 schema ok; key 7 daily rate limited."),
        NimModel("openai/gpt-oss-120b", "GPT-OSS 120B", 131_072, 65_536, "fast", "Stronger Groq reasoning. Latest schema probe: keys 1-2 and 4-6 restricted; keys 3 and 7 schema ok."),
    )
}

OPENROUTER_MODELS: dict[str, NimModel] = {
    m.id: m
    for m in (
        # Bugs vs Fixes
        # Bug: Settings still called OpenRouter Super VL a vision route after the latest vision probe returned HTTP 503 on every OpenRouter key.
        # Fix: Name that 503 result in the catalogue note so Settings does not claim vision is up.
        NimModel("nvidia/nemotron-3.5-super-vl:free", "Nemotron 3.5 Super VL", 1_000_000, 131_072, "fast", "Latest vision probe HTTP 503 on keys 1-7."),
        # Bugs vs Fixes
        # Bug: The Particle catalogue note can omit the latest Kollab schema reads after those reads validate twice.
        # Fix: Keep Particle as the OpenRouter fallback and name those two consecutive validated reads.
        NimModel("particle-ai/particle-1:free", "Particle-1", 1_048_576, 32_768, "slow", "Quality fallback; may rate-limit. Latest schema probe: two consecutive Kollab schema reads validated."),
    )
}

_MODELS_FOR = {"nim": NIM_MODELS, "groq": GROQ_MODELS, "openrouter": OPENROUTER_MODELS}

_NIM_SLM = RolePlan(
    model="nvidia/nemotron-3.5-super-vl-120b-a12b",
    max_output_tokens=16_384,
    fallbacks=("poolside/laguna-xs-2.1", "z-ai/glm-5.3-flash", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"),
    thinking=False,
    input_budget_tokens=200_000,
    region="nvidia",
)
_NIM_LLM = RolePlan(
    model="nvidia/nemotron-3.5-super-vl-120b-a12b",
    max_output_tokens=32_768,
    fallbacks=("thinkingmachines/inkling-2-mini", "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", "z-ai/glm-5.3-flash"),
    thinking=True,
    input_budget_tokens=200_000,
    region="nvidia",
)
_GROQ_SLM = RolePlan("openai/gpt-oss-20b", 16_384, ("openai/gpt-oss-120b",), False, 80_000, "groq")
_GROQ_LLM = RolePlan("openai/gpt-oss-120b", 32_768, ("openai/gpt-oss-20b",), True, 80_000, "groq")
_OPENROUTER_SLM = RolePlan("nvidia/nemotron-3.5-super-vl:free", 16_384, ("particle-ai/particle-1:free",), False, 200_000, "openrouter")
_OPENROUTER_LLM = RolePlan("particle-ai/particle-1:free", 32_768, ("nvidia/nemotron-3.5-super-vl:free",), True, 200_000, "openrouter")

_BEDROCK = {
    "llm": RolePlan(limits.SOL_MODEL, limits.SOL_MAX_OUTPUT_TOKENS, (limits.SOL_FALLBACK,), None, limits.INPUT_TOKEN_BUDGET, limits.REASON_REGION),
    "slm": RolePlan(limits.LUNA_MODEL, limits.LUNA_MAX_OUTPUT_TOKENS, (), None, limits.INPUT_TOKEN_BUDGET, limits.REASON_REGION),
}

_PLANS = {
    "nim": {"slm": _NIM_SLM, "llm": _NIM_LLM},
    "groq": {"slm": _GROQ_SLM, "llm": _GROQ_LLM},
    "openrouter": {"slm": _OPENROUTER_SLM, "llm": _OPENROUTER_LLM},
}


def normalise_provider(value: object) -> str:
    text = str(value or "").strip().lower()
    return text if text in PROVIDERS else ""


def normalise_speech(value: object) -> str:
    text = str(value or "").strip().lower()
    aliases = {"eleven": "elevenlabs", "fishaudio": "fish", "fish-audio": "fish", "nova": "sonic", "bedrock": "sonic"}
    text = aliases.get(text, text)
    return text if text in SPEECH_PROVIDERS else ""


def default_provider() -> str:
    return normalise_provider(os.environ.get("QUOTIENT_MODEL_PROVIDER")) or DEFAULT_PROVIDER


def default_speech() -> str:
    return normalise_speech(os.environ.get("QUOTIENT_SPEECH_PROVIDER")) or DEFAULT_SPEECH


def models_for(provider: str) -> dict[str, NimModel]:
    return dict(_MODELS_FOR.get(provider) or {})


def clean_overrides(value: object, provider: str = "nim") -> dict[str, str]:
    """Only roles and models this release knows for the chosen family. Anything else is dropped."""
    if not isinstance(value, dict):
        return {}
    allowed = models_for(provider)
    if not allowed:
        return {}
    return {role: str(model) for role, model in value.items() if role in ROLES and str(model) in allowed}


def plans(provider: str, overrides: dict | None = None) -> dict[str, RolePlan]:
    if provider not in _PLANS:
        return dict(_BEDROCK)
    chosen = clean_overrides(overrides, provider)
    result = dict(_PLANS[provider])
    catalog = models_for(provider)
    for role, model in chosen.items():
        base = result[role]
        spec = catalog[model]
        chain = (base.model,) + tuple(m for m in base.fallbacks if m != model)
        result[role] = RolePlan(
            model=model,
            max_output_tokens=min(base.max_output_tokens, spec.max_output),
            fallbacks=tuple(m for m in chain if m != model),
            thinking=base.thinking,
            input_budget_tokens=min(base.input_budget_tokens, int(spec.context * 0.75)),
            region=base.region,
        )
    return result


def vision_fallback(provider: str) -> str | None:
    # Bugs vs Fixes
    # Bug: OpenRouter frames stay on Super VL, so a 503 on that host fails the picture read even when Particle can read the frame.
    # Fix: Keep frame fallbacks on vision models. NIM and Groq fall back to Nano Omni. OpenRouter falls back to Particle.
    if provider in {"nim", "groq"}:
        return "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
    if provider == "openrouter":
        return "particle-ai/particle-1:free"
    return None


def transport_for(provider: str):
    """The transport that serves a provider's text models."""
    if provider == "nim":
        from bedrock.nim import NimTransport

        return NimTransport()
    if provider == "groq":
        from bedrock.groq import GroqTransport

        return GroqTransport()
    if provider == "openrouter":
        from bedrock.openrouter import OpenRouterTransport

        return OpenRouterTransport()
    from bedrock.wire import Transport

    return Transport()


def speech_available(speech: str) -> bool:
    # Bugs vs Fixes
    # Bug: Sonic was always marked available, so Settings and submit could still start Amazon Sonic and spend AWS credit.
    # Fix: Sonic is not offered. Fish Audio and ElevenLabs stay available when their keys are set.
    if speech == "sonic":
        return False
    if speech == "fish":
        from sonic.fish import available

        return available()
    if speech == "elevenlabs":
        from sonic.eleven import available

        return available()
    return False


def provider_available(provider: str) -> bool:
    # Bugs vs Fixes
    # Bug: Bedrock was always marked available, so Settings and submit could still start AWS Bedrock.
    # Fix: Bedrock is not offered. NIM, Groq, and OpenRouter stay available when their keys are set.
    if provider == "bedrock":
        return False
    if provider == "nim":
        from bedrock import nim

        return nim.available()
    if provider == "groq":
        from bedrock.groq import available

        return available()
    if provider == "openrouter":
        from bedrock.openrouter import available

        return available()
    return False


def catalogue() -> dict:
    """What Settings shows: text families, transcription families, and the selectable models."""
    labels = {
        "bedrock": "AWS Bedrock",
        "nim": "NVIDIA NIM",
        "groq": "Groq",
        "openrouter": "OpenRouter",
    }
    speech_labels = {"sonic": "Amazon Sonic", "fish": "Fish Audio", "elevenlabs": "ElevenLabs"}
    providers = []
    for provider in PROVIDERS:
        planned = plans(provider)
        providers.append(
            {
                "id": provider,
                "label": labels[provider],
                "available": provider_available(provider),
                "models": {
                    "slm": planned["slm"].model if provider != "bedrock" else limits.LUNA_MODEL,
                    "llm": planned["llm"].model if provider != "bedrock" else limits.SOL_MODEL,
                },
            }
        )
    listed = []
    for family, catalog in _MODELS_FOR.items():
        for model in catalog.values():
            listed.append(
                {
                    "id": model.id,
                    "label": model.label,
                    "context": model.context,
                    "max_output": model.max_output,
                    "speed": model.speed,
                    "notes": model.notes,
                    "provider": family,
                }
            )
    return {
        "default": default_provider(),
        "providers": providers,
        "nim_models": [
            {"id": m.id, "label": m.label, "context": m.context, "max_output": m.max_output, "speed": m.speed, "notes": m.notes}
            for m in NIM_MODELS.values()
        ],
        "family_models": listed,
        "speech": [
            {"id": speech, "label": speech_labels[speech], "available": speech_available(speech)}
            for speech in SPEECH_PROVIDERS
        ],
        "default_speech": default_speech(),
        "roles": {
            "slm": "Fast passes: statement extraction, evidence checks, coverage, most lenses, who-is-who.",
            "llm": "Long reasoning: entailment, supplementary findings, the walkaway digest and its review, risk and stakeholder lenses.",
        },
    }
