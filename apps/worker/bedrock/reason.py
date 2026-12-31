# Motivation vs Logic
# Motivation: Sol and Luna fill a registry schema at the vendor output maximum.
# Logic: Both passes send that schema, so a call ends when the object ends.
# An unconstrained first pass was still generating when the meeting should have published.
# A prompt that declares tools gets one tool round first, with no schema, so a
# function call can return before the fill. Sol falls back once. Luna does not.
# The vendor max_output_tokens value is unchanged.

from __future__ import annotations

import inspect
import json
import logging
import sys
import threading
import time

from bedrock.limits import (
    INPUT_TOKEN_BUDGET,
    LUNA_MAX_OUTPUT_TOKENS,
    LUNA_MODEL,
    REASON_REGION,
    SOL_FALLBACK,
    SOL_MAX_OUTPUT_TOKENS,
    SOL_MODEL,
)
from bedrock.turn import ModelTurn, ToolCall
from errors import AnalysisCancelled, InputTooLarge, NotInvocable, SchemaRejected
from registry.check import validate_json
from registry.load import Registry

logger = logging.getLogger("quotient.bedrock")

_MODELS = {
    "llm": (SOL_MODEL, SOL_MAX_OUTPUT_TOKENS, SOL_FALLBACK),
    "slm": (LUNA_MODEL, LUNA_MAX_OUTPUT_TOKENS, None),
}

# Seconds an analysis waits before asking again, after every model and key failed for a passing reason.
PATIENCE_SECONDS = (60.0, 180.0, 300.0, 600.0)
# Passes that only check or decorate a finished result: they are asked again once, then dropped.
CHECKING_PROMPTS = frozenset({"meeting.digest_review.v1", "meeting.answer_check.v1", "meeting.action_check.v1", "meeting.screen_use.v1", "meeting.chart.v1"})


def estimate_tokens(text: str) -> int:
    return len(text) // 4


class Reasoner:
    def __init__(self, registry: Registry, transport, plans: dict | None = None, patience: tuple[float, ...] = ()):
        self.registry = registry
        self.transport = transport
        self.fallback_log: list[dict] = []
        # provider.plans(): per role the model, limits and fallbacks. None keeps the pinned Bedrock release.
        self.plans = plans
        self.should_stop = None
        self.patience = patience

    def _role(self, role: str) -> tuple[str, int, str | None]:
        """(model, output limit, one Bedrock fallback) for a role."""
        if self.plans and role in self.plans:
            plan = self.plans[role]
            # OpenAI-compatible hosts rotate fallbacks inside the transport, not as a Bedrock second call.
            openai_host = plan.region in {"nvidia", "groq", "openrouter"}
            return plan.model, plan.max_output_tokens, (plan.fallbacks[0] if plan.fallbacks and not openai_host else None)
        return _MODELS[role]

    def complete(
        self,
        *,
        prompt_id: str,
        role: str | None,
        payload: dict,
        max_output_tokens: int | None = None,
        should_stop=None,
    ) -> ModelTurn:
        # Bugs vs Fixes
        # Bug: Cancel stopped later quality calls, but the Converse call already in flight still ran to the end.
        # Fix: Keep the stop flag on the reasoner so every respond() can abort that call.
        if should_stop is not None:
            self.should_stop = should_stop
        prompt = self.registry.prompt(prompt_id, expected_role=role)
        if prompt.model_role not in _MODELS:
            raise NotInvocable(prompt.model_role or "", "unpinned-role")
        _model, cap, _fallback = self._role(prompt.model_role)
        if max_output_tokens is not None and max_output_tokens != cap:
            raise ValueError(f"max_output_tokens must stay at the vendor maximum {cap}")
        schema = self.registry.schema(prompt.schema_id) if prompt.schema_id else None
        # Bugs vs Fixes
        # Bug: Counterevidence told the model to open spans, but both passes
        # forced a schema object and dropped function calls. opened_ids stayed
        # empty, so every claim failed closed and every lens saw no supported claim.
        # A later round that already held tool results still offered tools, so
        # the model opened spans again and never emitted searched_ids.
        # Fix: A tool prompt gets one round that can return function calls.
        # _fill is a worker control key, stripped before the model sees it, and
        # that round is schema-only.
        filling = bool(payload.get("_fill"))
        payload = {key: value for key, value in payload.items() if key != "_fill"}

        def raise_if_stopped():
            # Bugs vs Fixes
            # Bug: Cancel can land while a reasoner turn is validated, and that turn is still returned.
            # Fix: Stop before the turn leaves complete() if the meeting is already cancelled.
            if self.should_stop is not None and self.should_stop():
                raise AnalysisCancelled()

        if prompt.tools and not filling:
            trace, calls, cached_tools = self._tools(prompt, payload)
            if calls:
                raise_if_stopped()
                return ModelTurn(output={}, tool_calls=calls, trace=trace, cached_tokens=cached_tools)
            if not trace.strip():
                trace = json.dumps(payload, sort_keys=True, default=str)
            raw, cached_second = self._pass(prompt, schema, payload, schema_mode=True, trace=trace)
            cached_first = cached_tools
        else:
            trace, cached_first = self._pass(prompt, schema, payload, schema_mode=False, trace="")
            # Bugs vs Fixes
            # Bug: The fill pass saw only the first JSON object, not the cited
            # text, and replaced an entails label with neutral.
            # Fix: A first object that already validates is the turn.
            if schema is not None:
                try:
                    output = validate_json(trace, schema)
                except SchemaRejected:
                    output = None
                if output is not None:
                    raise_if_stopped()
                    return ModelTurn(output=output, trace=trace, cached_tokens=cached_first)
            raw, cached_second = self._pass(prompt, schema, payload, schema_mode=True, trace=trace)
        if schema is None:
            from registry.check import loads_object

            output = loads_object(raw)
        else:
            output = validate_json(raw, schema)
        raise_if_stopped()
        return ModelTurn(output=output, trace=trace, cached_tokens=cached_first + cached_second)

    def _respond(self, request: dict, prompt_id: str = "") -> dict:
        # Bugs vs Fixes
        # Bug: A 55-minute meeting failed at its last stage, 3.9 hours in, because the free hosts were rate limited for the length of one call.
        # Fix: When the transport says the failure is passing, wait and ask again, honouring cancel, before the call fails.
        for pause in self.patience[:1] if prompt_id in CHECKING_PROMPTS else self.patience:
            try:
                return self._send(request)
            except NotInvocable as exc:
                if not exc.passing:
                    raise
                print(f"model busy: {exc.code[:160]}; asking again in {pause:.0f}s", file=sys.stderr, flush=True)
                self._wait(pause)
        return self._send(request)

    def _wait(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while True:
            if self.should_stop is not None and self.should_stop():
                raise AnalysisCancelled()
            left = end - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 0.5))

    def _send(self, request: dict) -> dict:
        should_stop = self.should_stop
        if should_stop is None:
            return self.transport.respond(request)
        parameters = inspect.signature(self.transport.respond).parameters
        if "should_stop" in parameters:
            return self.transport.respond(request, should_stop=should_stop)
        box: dict = {}

        def run() -> None:
            try:
                box["value"] = self.transport.respond(request)
            except Exception as exc:
                box["error"] = exc

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        while thread.is_alive():
            if should_stop():
                raise AnalysisCancelled()
            thread.join(0.1)
        if "error" in box:
            raise box["error"]
        return box["value"]

    def _tools(self, prompt, payload: dict) -> tuple[str, list[ToolCall], int]:
        model_id, cap, fallback = self._role(prompt.model_role)
        request = self._request(model_id, cap, prompt, None, payload, False, "", tools=True)
        try:
            response = self._respond(request, prompt.id)
        except NotInvocable as exc:
            if fallback is None:
                logger.info("model_id=%s error_code=%s fallback=", exc.model_id, exc.code)
                raise
            logger.info("model_id=%s error_code=%s fallback=%s", exc.model_id, exc.code, fallback)
            self.fallback_log.append(
                {"model_id": exc.model_id, "error_code": exc.code, "fallback": fallback}
            )
            request = dict(request)
            request["model"] = fallback
            response = self._respond(request, prompt.id)
        calls = []
        for item in response.get("tool_calls") or []:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            arguments = item.get("arguments")
            if isinstance(name, str) and name and isinstance(arguments, dict):
                calls.append(ToolCall(name=name, arguments=arguments))
        return response.get("output_text", ""), calls, int((response.get("usage") or {}).get("cached_tokens") or 0)

    def _pass(self, prompt, schema, payload, *, schema_mode: bool, trace: str) -> tuple[str, int]:
        model_id, cap, fallback = self._role(prompt.model_role)
        request = self._request(model_id, cap, prompt, schema, payload, schema_mode, trace, tools=False)
        try:
            response = self._respond(request, prompt.id)
        except NotInvocable as exc:
            if fallback is None:
                logger.info("model_id=%s error_code=%s fallback=", exc.model_id, exc.code)
                raise
            logger.info("model_id=%s error_code=%s fallback=%s", exc.model_id, exc.code, fallback)
            self.fallback_log.append(
                {"model_id": exc.model_id, "error_code": exc.code, "fallback": fallback}
            )
            request = dict(request)
            request["model"] = fallback
            response = self._respond(request, prompt.id)
        return response.get("output_text", ""), int((response.get("usage") or {}).get("cached_tokens") or 0)

    def _request(self, model_id, cap, prompt, schema, payload, schema_mode: bool, trace: str, *, tools: bool) -> dict:
        plan = self.plans.get(prompt.model_role) if self.plans else None
        if plan is None and cap not in (SOL_MAX_OUTPUT_TOKENS, LUNA_MAX_OUTPUT_TOKENS):
            raise ValueError("refusing to send a max_output_tokens below the vendor maximum")
        budget = plan.input_budget_tokens if plan is not None else INPUT_TOKEN_BUDGET
        prefix_parts = [prompt.body]
        # Bugs vs Fixes
        # Bug: The final JSON pass of a tool prompt still listed the tool and the opening instructions. Bedrock does not
        # enforce a schema that uses oneOf, so the model tried to open spans again (or wrote prose) and the reply was
        # rejected; every claim then stayed unverified.
        # Fix: That pass names no tools and says it is the final step: answer with the JSON object, from what is above.
        if prompt.tools and not schema_mode:
            prefix_parts.append(json.dumps(prompt.tools, sort_keys=True))
        if schema_mode and schema is not None:
            prefix_parts.append(json.dumps(schema, sort_keys=True))
            if prompt.tools:
                prefix_parts.append(
                    "This is the final step. Do not call any tool and do not ask for more. Reply with only the JSON object "
                    "that fits the schema above, using what the earlier steps already found."
                )
        prefix = "\n".join(prefix_parts)
        user = trace if schema_mode else json.dumps(payload, sort_keys=True, default=str)
        if estimate_tokens(prefix + user) > budget:
            raise InputTooLarge(
                f"assembled input estimates above {budget} tokens; compact the state object"
            )
        # Bugs vs Fixes
        # Bug: A boolean prompt_cache_breakpoint on a string content field is
        # rejected: the marker has to sit on a cacheable content block.
        # Fix: Put mode explicit on an input_text block. The prefix stays the
        # cached span and the user text stays after it.
        effort = "xhigh" if prompt.model_role == "llm" else "medium"
        request = {
            "model": model_id,
            "region": plan.region if plan is not None else REASON_REGION,
            "max_output_tokens": cap,
            "effort": effort,
            "prompt_cache_options": {"mode": "explicit", "ttl": "30m"},
            "input": [
                {
                    "role": "system",
                    "content": [
                        {
                            "type": "input_text",
                            "text": prefix,
                            "prompt_cache_breakpoint": {"mode": "explicit"},
                        }
                    ],
                },
                {"role": "user", "content": [{"type": "input_text", "text": user}]},
            ],
        }
        if plan is not None and plan.region in {"nvidia", "groq", "openrouter"}:
            request["thinking"] = plan.thinking
            request["fallback_models"] = list(plan.fallbacks)
        if tools:
            request["tools"] = _function_tools(prompt.tools)
            request["tool_choice"] = "auto"
        elif schema is not None:
            request["text"] = {
                "format": {
                    "type": "json_schema",
                    "name": prompt.schema_id or prompt.id,
                    "schema": schema,
                }
            }
        return request


def _function_tools(tools: list) -> list[dict]:
    """Registry tool objects become Responses function tools. Schema keywords the vendor rejects stay off the wire."""

    functions = []
    for tool in tools:
        if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
            continue
        parameters = tool.get("parameters") if isinstance(tool.get("parameters"), dict) else {}
        parameters = {
            key: value
            for key, value in parameters.items()
            if key not in {"$schema", "$id", "title", "description"}
        }
        functions.append(
            {
                "type": "function",
                "name": tool["name"],
                "description": tool.get("description") if isinstance(tool.get("description"), str) else "",
                "parameters": parameters or {"type": "object", "properties": {}},
            }
        )
    return functions
