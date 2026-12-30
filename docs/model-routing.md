# Model routing: NVIDIA NIM, Groq, OpenRouter, Fish Audio and ElevenLabs

The text analysis (statement extraction, evidence checks, lenses, the walkaway digest, who-is-who) can run on
**NVIDIA NIM** (the default), **Groq**, or **OpenRouter**. AWS Bedrock is listed and not offered.
The choice is made in **Settings → Models**, is stored in the browser, and is sent with each meeting when it is started.
A meeting records the provider it used; changing the setting never changes a running meeting.

Transcription can run on **Fish Audio** (default) or **ElevenLabs**. Amazon Sonic is listed and not offered. The live video event scan
(TwelveLabs Pegasus on Bedrock) is not started. A saved scan can still be restored. Frame reading uses NIM Super VL when
the text family is NIM or Groq, and OpenRouter Super VL when that family is chosen.
A **transcript upload** needs no transcription. Frame reading turns thinking off, matching the SLM plan. Frame reading falls back to Nano Omni on NIM, not to Laguna. OpenRouter frames fall back to Particle.
On HTTP 429, Groq and OpenRouter wait and retry for up to ten minutes. Each model gets its own wait window, so a rate-limited primary does not expire the fallback. OpenRouter sends `reasoning.enabled` false when the plan turns thinking off.

## How routing works

`apps/worker/bedrock/provider.py` holds a `RolePlan` per role. The two roles come from the prompt registry:

| Role | Used for | NIM plan |
| --- | --- | --- |
| `slm` (easy, bounded) | claim extraction, counter-evidence, coverage, most lenses, answer checks, who-is-who | NIM `nemotron-3.5-super-vl-120b-a12b`, **thinking off**, 16k output |
| `llm` (complex, long reasoning) | entailment, supplementary findings, digest and its review, risk, stakeholder and dependency lenses | NIM `nemotron-3.5-super-vl-120b-a12b`, **thinking on**, 32k output |

`apps/worker/bedrock/nim.py` (`NimTransport`) has the same `respond(request)` contract as the Bedrock transport, so the
Reasoner is unchanged. It routes each call the way FreeRouter does:

1. Keys come from `NVIDIA_NIM_API_KEY_1..9` / `NVIDIA_NIM_API_KEYS` (local `.env`) or the Secrets Manager secret named by
   `NIM_SECRET_ARN` (AWS). A key is picked at random among those not cooling down; each key is paced to 30 requests a
   minute (NVIDIA's free tier is about 40).
2. On HTTP 429 the key cools down for that model (30 s). 401/403 retires the key for the process. 402 cools it for 2 min.
   5xx and transport errors move to the next key.
3. A 400 that names unsupported schema keywords (`Unimplemented keys: ["uniqueItems"]`) is retried once on the same model
   with those keywords removed; any other format rejection falls back to JSON-object mode (the schema is already in the
   prompt and the Reasoner validates the result either way).
4. 404/410/413/503 or an **empty reply** (a reasoning model that spent its whole budget thinking) moves to the next model in
   the plan: super → laguna → GLM → nano for `slm`; super → inkling → nano → GLM for `llm`. At most 7 dispatches per call.
5. An analysis does not give up there when the failure is passing (HTTP 429 or 5xx, a timeout or a dropped connection):
   it waits 60, 180, 300 and 600 s, asking the whole chain again after each wait, and stops waiting at once if the meeting
   is cancelled. This applies to NIM, Groq and OpenRouter. A refused key, a missing model or a rejected request is not retried.
6. If everything still fails the meeting fails with "NVIDIA NIM did not answer after trying every model and key."

## Evidence (live probes, 28 December 2026, Quotient schema probe; NIM, OpenRouter, Particle and GLM rechecked 29 December 2026)

Strict `json_schema` still needs `uniqueItems` stripped. After that:

| Model | Probe | Verdict |
| --- | --- | --- |
| `nvidia/nemotron-3.5-super-vl-120b-a12b` | text HTTP 200 on keys 1-7; vision HTTP 503 on keys 1-7 | **Primary** for both roles |
| `thinkingmachines/inkling-2-mini` | schema ok on keys 1-7 | Long-reasoning fallback |
| `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | two consecutive schema reads validated on keys 1-7; vision timed out on keys 1-7 | Fallback |
| `poolside/laguna-xs-2.1` | schema ok on keys 1-7 | Fast fallback |
| `z-ai/glm-5.3-flash` | HTTP 429 on keys 1-6; key 7 HTTP 200 without a validated schema | Last fallback |
| `nvidia/nemotron-3-ultra-550b-a55b` | HTTP 404 | **Not offered** |
| Groq `openai/gpt-oss-20b` / `120b` | 20b keys 3 and 7 daily rate limited; 120b keys 3 and 7 schema ok; keys 1-2 and 4-6 restricted | Groq family |
| OpenRouter Super VL | schema HTTP 503 | OpenRouter primary vision |
| Particle-1 | two consecutive Kollab schema reads validated | OpenRouter frame fallback |
| Fish `transcribe-2-pro` | needs `ignore_timestamps=false` for word segments | Transcription |
| ElevenLabs `scribe_v2` | word timestamps in seconds | Transcription |

Agreement with FreeRouter's own evidence (`src/lib/models/catalog.ts`, `docs/OPERATIONS.md`): its "ready" NVIDIA models are
the first four rows; DeepSeek V4.1 Flash fails the schema probe there too; GLM 5.3 Flash is slow through a gateway but passes
when called directly. FreeRouter never injects `max_tokens`; Quotient sets it explicitly because reasoning models otherwise
return no visible answer.

## Local frame fallback (29 December 2026)

NIM reads video frames first. On a local run with `FREE_ROUTER_LOCAL_API_KEY` set, a frame NIM cannot read goes to the local FreeRouter gateway (`fr-vision`, default `http://127.0.0.1:3301/v1`), NIM is skipped for five minutes, and the meeting carries a note saying how many frames the gateway read. At most two frames are with the gateway at once; a busy gateway is asked again after 15, 30 and 60 s. A frame it still cannot read is skipped and counted once it has read others, and it is left alone after three such frames in a row. Staging never uses the gateway. The owner allowed this knowing that frames then reach the gateway's upstream free tiers. Probes on one real frame on 29 December 2026: Super VL HTTP 503, Nano Omni and Kimi K3.1 Pro timed out at 60 s, Gemma 3 HTTP 404, GLM 5.3 Flash HTTP 429, and `fr-vision` returned a validated read every time.

## Where the choice lives

- Browser: `localStorage["quotient.models.v1"]` = `{ provider, overrides }`.
- MCP: `submit_meeting` takes `model_provider` (`nim` | `groq` | `openrouter`), `speech_provider`
  (`fish` | `elevenlabs`) and `model_overrides` (`{ slm?, llm? }`, proven models of that family only).
  `model_options` lists providers, availability and the model list. Server default: `QUOTIENT_MODEL_PROVIDER`
  (unset = NIM) and `QUOTIENT_SPEECH_PROVIDER` (unset = Fish).
- Row: `model_provider`, `model_overrides`. Reindex reuses the row's provider. `get_meeting` names recorded `model_overrides`, or stays empty when the meeting never stored them.
- AWS: secret `axion-meeting-staging/nim` (JSON `{"keys": ["nvapi-…", …]}`), read by the API and worker roles only.

## Deployed frame fallback (30 December 2026)

A deployed worker with `QUOTIENT_BEDROCK_FRAMES=1` (the CDK sets it on the worker only) sends a frame NIM cannot read to Claude Haiku 5.5 on Bedrock in Sydney (`au.anthropic.claude-haiku-5-5`, low effort), under the same limits and with the same note on the meeting. A local run never does this. It has not been run live: the agent that built it does not spend the owner's Bedrock credit. NIM vision was still down on 30 December 2026 (Super VL HTTP 429 and 503, Nano Omni and Kimi K3.1 Pro timed out, GLM 5.3 Flash 429, Gemma 3 404).
