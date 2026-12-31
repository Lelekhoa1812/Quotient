# Quotient hardening ledger

Living record of the UX, evidence-integrity and reliability work. Status words are used strictly:
**verified** = reproduced before and checked after in the running app or by a test that fails without the fix;
**implemented** = changed and covered by a test or typecheck, not yet exercised end to end;
**open** = known, not fixed; **blocked** = needs a decision or a dependency.

Baseline: branch `main`, HEAD `20b8c7c`, plus ~50 uncommitted working-tree files from earlier work (treated as authoritative; nothing was reverted).
Local topology: portal `:3000` (Next dev), MCP API `:8080` (uvicorn, in-process worker port), MinIO container `engine-minio-1` `:9000`, bucket `axion-meeting-local`, ledger `.local/run/meetings.json`. Worker reads media from `derivatives/<object_key>` on disk and uploads a playback copy to MinIO.

## Verified baseline (before changes)

| # | Finding | Evidence | Source |
|---|---|---|---|
| B1 | The "black screen" is the fixture: `derivatives/local-synthetic-20m.mp4` is 160x90, 1 fps, every frame luma 0. All 5 local meetings used it. Playback itself works (206 Range, CORS, faststart, `readyState` 4, seeks). | ffprobe + decode of all 1200 frames; `<video>` state in the real browser; curl Range/CORS | observed |
| B2 | The player stretched any video into a ~967x218 box and remounted (losing position) on every `reload()`. | DOM measure; code `player.tsx` | observed |
| B3 | A run died after ~40 min of model work: `SchemaRejected: 'origin' was unexpected`. The fallback action draft added `origin`, which the shipped action schema forbids. Tests passed because the test fixture contracts allow `origin` (fixture drift). | `.local/run/meetings.json` failure_message; schema read | observed |
| B4 | The coverage and supplement stages were sent `span_ids`, but their contracts name other inputs, and nothing enforces `input.include`. The model could not see what it was asked to compare, so coverage never closed and `ready` was unreachable. | prompt yaml vs `quality.py`; 0 omissions across 3 ledgers | observed |
| B5 | A lens that fails or times out was stored as `none_in_transcript`. The API also reports `none_in_transcript` for any dimension without a *published* finding, so held findings read as "absent". | `quality.py`, `gate.py`; kSGSi: 38 supported commitment claims, commitment = none | observed |
| B6 | One failed extraction window ended extraction for the rest of the meeting; entailment ran on claims with no resolvable quote (~700 wasted calls/run). | `quality.py` | repository-confirmed |
| B7 | UI leaked internals: `none_in_transcript`, raw `decision_status`/stance/dimension, "Pegasus/Sonic", seam/coarse badges, speaker-hypothesis table, aggregation enums, "graph page", worker error text. 4 of 7 stored charts were hidden, seek buttons never rendered, durations were raw ms. | component audit + live DOM | observed |
| B8 | The Brief tab flashed "no brief" during load; the page had no loading state. | live capture | observed |
| B9 | There is no way to resolve a review item; copy implied one. | no MCP tool; UI copy | repository-confirmed |
| B10 | Local storage: 20 orphaned per-meeting uploads (265 MiB); no retention code anywhere. | bucket vs ledger diff | observed |
| B12 | The real 1280x720 recording (`derivatives/meeting-20m.mp4`) never completes: Sonic transcription is rejected at ~15 min with `validationException ... blocked by our content filters` (reproduced in 2 runs, 2026-10-08, task glKjhun4...). One rejected 6-minute segment failed the whole meeting and discarded the segments already transcribed. Cause of the filter itself: **unknown** (provider-side; audio of segment 3, 12:00-18:00). | `.local/run/bench-real20m-a.log` | observed |
| B13 | The MIT 18.06 slice (real content, 480x352) also fails in Sonic: `validationException: Invalid input request` at ~730 s, i.e. the 6-minute handoff into the third session (earlier meeting `OTixu4...` failed the same way). Ruled out by controlled probes (short silent sessions, same transport): history size (0, 5, 40, 120, 366 items, 12 KB), history as one blob. Not valid evidence: unpaced 60 s windows, which time out on TLS write (a flooding artifact, different error). Cause: **unknown**; paced Sonic-only reruns are in progress. | `scripts` probes in the session scratchpad | observed |
| B14 | **Real recordings were unplayable** (distinct from the black fixture): in local MinIO mode the worker uploads a playback copy to `derivatives/<meeting_id>-0.mp4`, but `media_url` signed the submitted `object_key`, which is only in the bucket if hand-uploaded (true for the synthetic fixture). Browser: `MEDIA_ERR_SRC_NOT_SUPPORTED`, HEAD 403 for `/axion-meeting-local/derivatives/meeting-20m.mp4`. | live browser on meeting `Miwaj8Ynp7EBtyZd` | observed |
| B15 | **Sonic transport bug**: the socket is non-blocking but all four writes used `sendall()`, which raises `SSLWantWriteError` when the send buffer is momentarily full. Two concurrent streams failed sessions with it (and with "send window did not open"). Earlier I mislabelled this as a flooding artifact; it is an application bug. | `wire.py:532`; failures in api.log | observed |
| B16 | Content-filter rejection of one segment is **deterministic** (same 6-minute audio, rejected twice with different leading errors); retrying it only wastes minutes. | diagnostic run, 2026-10-08 | observed |
| B17 | **Tool-declaring prompts were never executed.** All ten evidence lenses and the coverage supplement declare an `open_span` tool. The reasoner answers such a prompt with a tool call and an empty output; the callers read `{}` as a real answer. Lens: empty -> `none_in_transcript` (a false "nothing in the transcript"). Supplement: `answered 0, claims 0, omissions 0` on every batch, so coverage never closed. | api.log `coverage supplement batch N: ... answered 0`; direct lens probe returned `output {}` + 6 tool calls | observed |
| B18 | The lens payload gave the model no span ids although the contracts require `owner_span_id` / `agreement_span_id` / `due_span_id`; the commitment lens opened **claim ids** instead. | direct probe: `open_span('claim-0-5')` | observed |
| B11 | Gate semantic: meeting is `ready` only if zero held claims, full coverage, no gaps. 0/3 claim-bearing ledgers passed; held share was 83%. Policy is a documented partner contract (`MCP.md`). | ledger counts | observed |

## Changes (all in working tree, uncommitted)

### Backend / worker
- `apps/worker/loop/quality.py`: fallback action no longer sends `origin` unless the loaded schema declares it, and a rejected draft is skipped, not fatal (**verified**: new test runs against shipped contracts). Coverage stage rewritten: code-derived uncovered set is authoritative, contract-shaped payloads, 20-span supplement batches with unique claim ids (**implemented**, test `test_coverage_and_supplement_payloads_match_their_contracts`). Extraction continues after a failed window and stops after 3 consecutive failures; entailment skipped when no span contains the quote (**implemented**, tests). Lens failure returns `not_evaluated` (**implemented**, test).
- `apps/worker/sonic/client.py`: a rejected transcription segment is retried once on a fresh session (partial text dropped), then recorded as an `untranscribed` span; the quality loop turns it into a coverage gap, so the meeting finishes in review with the missing part named instead of failing (**implemented**, 2 tests; **not yet exercised against the live service**: the API must be restarted to load it, and a restart would have discarded the benchmark running at the time). The portal shows "Not transcribed" in the transcript and the To check list.
- `apps/worker/bedrock/wire.py`: writes wait for socket writability (`_send_all`), 2 tests. `apps/worker/sonic/client.py`: a segment rejected by the content filter is re-run in 90 s windows so only the rejected window is lost; per-session failures are logged. `apps/worker/quotient/port.py`: local playback signs the per-meeting upload when present (3 tests). **All three implemented and unit-tested; live verification pending the next restart** (restarting would have discarded in-flight runs).
- `apps/worker/graph/lenses.py`, `publish.py`, `quotient/port.py`, `apps/api/quotient/worker/memory.py`: `not_evaluated` dimension state persisted; blocks `ready`.
- `apps/api/quotient/graph/gate.py`: dimension rows carry `state` (`findings` | `none_in_transcript` | `not_evaluated`) and `held_findings` on none rows; any `not_evaluated` lens blocks `ready` (**implemented**, 2 API tests). **Contract change is additive**; `withheld` semantics and `MCP.md` are unchanged.
- `scripts/bench_meeting.py`: reusable benchmark harness (submit, poll, record graph + summary).

### Portal (`apps/web`)
- New presentation layer `lib/present.ts` (one map per contract enum; unknown values fall back to neutral wording, never the raw code) and `lib/insights.ts` (charts derived only from stored entities). 13 unit tests (`npm test`).
- Rewritten: Brief (partial-brief notice, evidence on click), Key points (topic tabs, "Not mentioned in the video" only when the lens looked and found nothing; otherwise "N points not yet confirmed" / "could not be analysed"), Transcript (one searchable conversation, original wording on demand, corrections report real failures), To check (grouped by reason, repeats merged), Insights (4-5 purpose-built charts with table views), Status (plain steps, confirmed stop), Downloads, evidence panel (only when something is selected).
- Player: aspect ratio fixed; a recording with no picture plays in a native audio control with an explanation (**verified** in the browser on the black fixture); no remount on reload.
- Removed from ordinary view: timeline strip with seam/coarse markers, speaker-hypothesis table, raw/synthesized dual panes, aggregation names, worker ids. Underlying data and exports are untouched.
- Smaller fixes: loading states, "Remove from list" confirmation, home list no longer drops rows past 20, settings and navigation wording.

### Local storage (approved by the user)
- Deleted 20 orphan objects (264.96 MiB) from `axion-meeting-local` by explicit key, and 16 regenerable scratch files (~70 MB) under `.local/run` and `derivatives`. Ledger backed up as `.local/run/meetings.json.bak-*`. Bucket 41 -> 21 objects. Other buckets and containers untouched.

## Test evidence
- `.venv/bin/python -m pytest tests/worker -q` -> 83 passed (was 78)
- `tests/api` -> 30 passed (was 28), `tests/contracts` -> 11, `tests/jev` -> 21 (run each directory separately; the two `conftest.py` files collide when combined)
- `cd apps/web && npm test` -> 13 passed; `npx tsc --noEmit` -> clean

## Round 2: pressure testing (adversarial reviews, failure injection, rubric evaluation)

Method: two independent read-only reviewers (security/robustness; correctness of the round-1 changes), a rubric-based evaluator (reads the full transcripts against the Briefs), live failure injection on the running pipeline, and browser audits. Each finding was verified before fixing; two reviewer claims were wrong and are not acted on (the ledger file is already mode 600; `ReportFindings` was not needed).

### Defects found and fixed (all with tests; "live" = also verified in the running app)
| # | Defect | Fix |
|---|---|---|
| R1 | **CSRF on `/api/settings`**: any web page could POST text/plain to 127.0.0.1:3000 and rewrite `.env` (the model credentials). Confirmed live (HTTP 200 from a foreign Origin). | Same-origin + `application/json` required; now 403 (live). Only the two keys the worker reads are writable. |
| R2 | **Cross-tenant replay**: checkpoint store keyed by the raw client idempotency key in a process-wide store; two subjects with the same key shared one analysis. | Key scoped by subject. |
| R3 | **Auth bypass failed open** when `QUOTIENT_ENVIRONMENT` was unset or misspelled. | Env flag honoured only when the environment is exactly `local`. |
| R4 | Misconfiguration hidden: my Sonic recovery treated `NotInvocable` and HTTP 401/403 as "not transcribed". | Permanent failures fail the meeting; all-windows-rejected fails the meeting. |
| R5 | Cancel did not stop spending (Sonic stream and ~1,500 model calls continued). | Stop signal through ingest, Sonic frames and the quality budget. **Live:** cancelled meeting stayed cancelled, 0 further calls. |
| R6 | Restart re-ran every unfinished meeting forever. | Resume capped at 2. **Live:** a meeting killed mid-run resumed and finished. |
| R7 | Failure messages leaked local paths and `ffprobe` command lines; "no audio track" read as "unreadable". | Plain sentences; raw detail goes to the log only; `NoAudioTrack`; legacy rows masked at the API. |
| R8 | ffmpeg/ffprobe/aws calls had no timeouts; failed silence detection read as "all speech". | Timeouts; fail closed. |
| R9 | **Activity chart counted silence and untranscribed windows as speech** (276 silence spans per run). | Allowlist of transcribed speech. |
| R10 | **"Not mentioned in the video" asserted when statements were merely unconfirmed or audio was missing.** | Wording only when nothing is unconfirmed and nothing missing; otherwise "No confirmed points on this topic" + pointer to To check. |
| R11 | Actions marked **accepted** with no agreement span (the commitment lens contract says such a row stays proposed). 5 of 6 lecture "actions" were teaching moves. | Accepted requires owner span AND an agreement span in this meeting. |
| R12 | **False "contradicted" labels**: any counter-search quote condemned a claim, even a quote that supports it. | A contradiction needs a verbatim quote that does not itself entail the claim. |
| R13 | Lens failure after a provider error aborted the whole analysis. | Failure -> `not_evaluated`; missing model access still fails loudly. |
| R14 | Coverage stage and gate defined "covered" differently. | Same definition (the span a quote resolved to). A failed auditor call no longer skips the supplement. |
| R15 | The downloads for a meeting needing review (PDF, web page) were an empty "withheld" page although the portal showed 15 confirmed sentences. | Partial brief with a notice; MCP brief resource unchanged. |
| R16 | Caption cues overlapped (two captions on screen). | Cue ends cut at the next cue's start. |
| R17 | Actions showed a whole transcript line as "Owner". | Shows what was said and when, labelled as such. |
| R18 | Settings page edited model/region values the worker never reads. | Read-only, with an explanation. |
| R19 | Home list showed "Queued" for finished meetings while loading, used first-seen times, only looked up the 20 newest rows, and named every meeting "Untitled meeting". | Every row is looked up (newest first, in batches); no placeholder status; `get_meeting` returns `updated_at` and `source_name` (additive); verified live: 32 of 32 rows resolved, titles are file names. |
| R20 | Portal: seek reset on every tab change; clicks raced; failed edits reported success; a meeting opened mid-run never refreshed; invisible keyboard focus on the upload control; tab keyboard support; focus lost on closing the evidence panel; nested interactive Brief sentences; in-progress player said "could not be loaded". | Fixed individually; verified in the browser (arrow keys, focus, in-progress view). |
| R21 | Unbounded request bodies (buffered before the size check) and unbounded MCP sessions. | Bounded (413); session cap. |
| R22 | CSV export formula injection. | Cells starting `= + - @` are neutralised. |
| R24 | **Long runs lost all progress** on a failure; credential expiry mid-run was reported as a generic failure. | Credentials re-read once; actionable message; per-owner transcript cache (implemented, unit-tested, not yet live-verified). |
| R23 | Question/gap topics said things "remain unanswered" that later parts of the recording answered. | Topic renamed "Questions raised"; Brief sentences resting only on those topics carry a note. Prompt change pending (below). |

Tests added or hardened this round: 118 worker (was 95), 38 API (was 30), 21 web (was 14). Three tests that passed vacuously were rewritten so they fail without their fix.

### Independent rubric evaluation (scores 1-5, by an evaluator who read the full transcripts)
| Criterion | Sales call | Lecture |
|---|---|---|
| Faithfulness of Brief and findings | 2 | 2 |
| Citation accuracy (15 claims) | 4 (14/15) | 4 (15/15) |
| Completeness (recall of the 7-8 key points) | 1 (about 1.5/8) | 1 (about 1.5/7) |
| Usefulness to someone who did not attend | 1 | 1 |
| Actions | 2 | 1 |

**Reading this honestly:** the evidence layer is sound (every cited quote, 243 of 243, appears verbatim in its span) but the *selection and framing* layer is weak. The Brief is built from the 19-58 confirmed claims; most substantive content (for example "about 1,000 orders a day", "pivots 1, 2 and 5", "determinant is 10") sits in the 63-69 claims that end "unresolved". Findings of type question/gap assert "unanswered" without seeing the later answer. A reader would not learn what either recording was about. The score for faithfulness would be higher with R11, R12 and R23 in place; this has not been re-measured.

### Soak test: the user's 84-minute recording (`src/meeting.mp4`, 14 segments)
| Result | Evidence |
|---|---|
| **Failed at 54 minutes** (3,272 s) with `sonic HTTP 403` | `.local/run/bench-long84.log`; `aws sts get-caller-identity` returned `ExpiredToken` at 10:29Z. The AWS session on this machine lapsed mid-run; `export-credentials` still advertised a later expiry, so the app's refresh margin did not help. |
| 7 of 14 segments had completed; two needed recovery | segment 2 content-filtered (only the 90 s window 900-990 s lost, as before); segments 5 and 7 hit a transient `Invalid input request` and recovered on retry |
| All 54 minutes of finished transcription were discarded | results were kept only when the whole analysis completed |
Consequences implemented: credentials are re-read once on 401/403 and the failure message says to sign in again; finished segments are cached per owner and audio so a retry streams only the missing ones (`sonic/cache.py`, 3 tests, not yet live-verified). **Blocked:** no further live Sonic run is possible until the AWS sign-in on this machine is renewed; this is outside the app and outside what I may do (it is a credential). The 84-minute analysis (Brief and UI at scale) therefore has **not** completed once.

### What this round did not fix (open, with the evidence)
1. **Completeness.** Roughly half of all claims end "unresolved"/"gap". The rules that decide this are strict (both models must agree; the set of spans the counter-search reports must equal the set opened; the quote must sit in one span). Claim rows now persist the verdict (`sol`, `luna`, search/open match, quote resolved) so the cause can be measured on the next run instead of guessed. Loosening any of them is a threshold decision for the owner, not something to change unmeasured.
2. **Educational content** (no concept summary; teaching moves read as commitments). Needs a content-type aware mode. Not started.
3. **Prompt wording** for the question and gap lenses ("open question", "unresolved") and the synthesis step. Edited after the 84-minute soak so the running analysis is not contaminated.
4. Speaker attribution is absent on every run; every line reads "Unnamed speaker".
5. Token verification waits on a worker thread; the brief.html loads the pinned Mermaid UMD build with Subresource Integrity; the portal sanitises drawn diagrams with DOMPurify.

## Completion gates (strict status)
| Gate | Status | Evidence / reason |
|---|---|---|
| Black-screen video fixed and verified in the running frontend | **met** | Real 1280x720 recording plays and seeks (5:00 and 18:26 checked) in the portal; picture-less recording plays as audio with a note. Two separate causes: black fixture, and a missing playback object. |
| No unnecessary engineering instrumentation or raw machine terms | **met for the meeting workspace** | Presentation layer + code sweep; 13 unit tests. The Assistants (MCP connection) page still shows connection headers by design. |
| Layout and interactions validated | **partly met** | Browser-checked at desktop and 375 px (no overflow), evidence navigation, empty/loading states. No automated accessibility audit and no keyboard-only walkthrough was run. |
| Charts communicate real validated data | **met** | Derived only from stored entities, table alternative, tests; verified on the 20-minute meeting data. Not verified with multi-speaker data (no run had speaker attribution). |
| Brief is meaningful, traceable and handles unsupported conclusions | **partly met** | Real meeting: grounded and traceable (click -> exact quote and time, verified). Lecture: not meaningful as a summary of the concept; spurious "commitments"; some model-suggested actions are auto-accepted when an owner span resolves. |
| Local processing succeeds through the configured storage and workers | **met** | 5 full runs of each recording through MinIO, worker port and portal; last two completed. |
| Critical regressions, failure conditions and evidence-integrity checks pass | **partly met** | 95 worker, 30 API, 11 contract, 21 jev, 13 web tests pass; 0 citation mismatches in about 730 citations across runs. Silence, unavailable-media and interrupted-processing cases are unit-tested, not executed end to end. |
| Acceptance thresholds met with reproducible evidence | **not met** | No thresholds were authorised or set. Meetings still end `needs_review` (coverage incomplete). |
| No release-blocking defect | **not met** | See Open below: deterministic content-filter rejection loses audio, review items cannot be resolved, ~12% of speech spans remain unaccounted for, scenarios C/D/E not run. |

**Conclusion: not declared commercially ready.**

## Open / blocked
- Content-filter rejection of one 90 s window of the real recording (900-990 s) is deterministic and cannot be recovered; it is named as "Not transcribed". Cause is on the provider side.
- 11-13% of speech spans end with no claim, gap or omission; the supplement answers every batch but not every span, and the API and worker still define coverage differently.
- Auto-accepted model actions: an action with a resolved owner span is stored `accepted` without a person; the UI now says "Owner stated in the recording" for those. Whether that should stay `proposed` is a product decision.
- Speaker attribution is absent on all runs (0 spans attributed), so every line reads "Unnamed speaker".
- No automated accessibility audit; no keyboard-only walkthrough.
- Review items cannot be resolved by a person (no tool). Product decision needed before building one.
- Quote resolution requires a single span; 84% of Sonic spans end mid-sentence, so many claims lose their citation. Fixing this changes the citation model; deferred pending real-content numbers.
- `numeric_failed` is never produced by the worker; `gap` is collapsed into `unresolved` by the API.
- Cancel does not stop in-flight model calls; restart re-runs all queued/working rows from scratch.
- The Assistants page (formerly "MCP") still shows connection headers; it is an integration screen by design.

## Benchmark results
### Scenario A: real meeting recording (`derivatives/meeting-20m.mp4`, 1280x720, 20:00)
| Run | Code | Outcome |
|---|---|---|
| a (04:53Z) | before recovery | **failed** at 940 s in transcription (content filter); whole meeting lost |
| b (05:16Z) | session retry only; two streams concurrent | completed `needs_review` in 23 min. 419 spans (141 speech, 276 silence, 2 untranscribed = 12 of 20 min lost to the transport bug + content filter), 43 claims (19 confirmed, 24 not yet confirmed), 42 citations, **0 offset or verbatim mismatches**, 12 findings, 7 brief sentences, 1 action, 30 coverage gaps (72 spans), 33 speech spans with neither citation, gap nor omission |
Content: a software-vendor sales call. Brief sentences are grounded (spot-checked against spans); thin because 60% of the audio was not transcribed.

### Scenario B: educational lecture (MIT 18.06 L2, Strang, 20-min slice from 3:00; source archive.org/details/MIT18.06S05_MP4, CC BY-NC-SA)
| Run | Outcome |
|---|---|
| first (04:09Z) | failed at ~12 min (`Invalid input request`, transient provider error at a handoff) |
| second (04:53Z, concurrent with A-b) | completed `needs_review`. 218 speech spans, 1 untranscribed segment (360-720 s, transport bug), 82 claims (36 confirmed, 38 gap, 7 unresolved, 1 contradicted), 78 citations, **0 mismatches**, 10 findings, 8 brief sentences, 4 actions |
Transcript fidelity vs the OCW captions (ground truth is itself imperfect): **on the transcribed portion WER 0.16, word recall 0.92, precision 0.87** (1,652 reference words). Whole slice: WER 0.43 / recall 0.66, dominated by the lost segment.
**Intelligence-quality finding (observed):** the Brief for the lecture is a list of "Progress" and "Question raised" lines ("What is the multiplier?"). It does not state the concept being taught (elimination via matrices). The ten lenses are meeting-oriented (decisions, commitments, risks); nothing summarises explanatory content. This is a product gap for educational content, not a transcription gap. No change made (new analysis capability = scope decision).

### Scenarios C, D, E
Not run. Only scenario B was approved for download; the candidates are recorded here for a later decision: C1 CC/Berkman "The Commons" panel (archive.org/details/CC-BerkmanPanel.m4v, 351 MB, CC BY), C2 US v. Skrmetti oral argument (supremecourt.gov, audio + transcript), D1 2007 NCLB joint hearing (archive.org/details/house.hbs.mars.hrs06ED_W2175_070313, 1.07 GB, uploader's public-domain claim). The silent-period and unavailable-media failure cases are covered by unit tests only, not executed runs.

### Iteration table (same two recordings, both runs concurrent each time)
| Run (code) | Real meeting: speech spans / untranscribed / claims (confirmed) / brief / omissions | Lecture: speech spans / untranscribed / claims (confirmed) / brief / omissions |
|---|---|---|
| b/2nd (session retry only) | 141 / 12 min / 43 (19) / 7 / 0 | 218 / 6 min / 82 (36) / 8 / 0 |
| c/3rd (+ transport fix, 90 s window recovery) | 310 / 90 s / 110 (43) / 13 / 0 | 315 / 0 / 96 (34) / 7 / 0 |
| d/4th (+ tool executor for lenses and supplement) | 312 / 90 s / 127 (54) / 12 / 32 | 313 / 0 / 127 (54) / 7 / 15 |
Run d: supplement `asked 20, answered 20, claims 9, omissions 11` per batch (was `answered 0`). Commitment lens (and Stakeholder on the real meeting) reported `not_evaluated` (honest) because the model opened claim ids (B18). 0 citation mismatches in every run (about 490 citations in total).
| e/5th (+ lens payload carries span ids, claim ids resolve to spans) | 313 / 90 s / 126 (56) / 15 / 31 | 315 / 0 / 123 (58) / 13 / 34 |
Run e: **all ten dimensions evaluated** (none `not_evaluated`); Commitments and Stakeholders now return findings on the real meeting; findings 25 and 25; actions 5 and 6; 36 of 313 and 41 of 315 speech spans still have neither a citation, gap nor omission (11-13%); coverage still `incomplete`, so both stay `needs_review`. 0 offset mismatches in 243 citations. Elapsed 35 and 33 minutes.

**Speed:** the full pipeline took 23-38 minutes per 20-minute recording (transcription is paced in real time, about 6 minutes per segment, then roughly 1,500 model calls).

## Round 3: from evidence dump to a walkaway (2026-10-08/09)

Trigger: the owner judged the analysis, charts and key points "mostly noise", the UX poor, subtitles missing, the video badly placed, and meeting submission from the UI broken. Method: three Haiku read-only investigations (upload, captions/layout, analysis architecture), a Haiku plan review, Haiku Jev thesis tests (27 live calls), and **blind Haiku rubric evaluators** that write their own key-point list from the full transcript before reading the digest.

### Defects found (all verified) and fixed
| # | Defect | Fix | Status |
|---|---|---|---|
| C1 | **A meeting could not be submitted from the UI at all.** Portal sent no `object_key` (API rejected it); no upload target was ever issued; the elicitation reply could not carry a key; nothing put browser bytes where the worker reads. | Signed PUT target minted by the server (`uploads/{task_id}/...`), `apps/worker/media/storage.py`, worker downloads the object, portal PUTs with progress; the server analyses only the key it issued and only after the stored object exists. | **verified live**: a recording submitted from the page ran to completion. 6 API + 3 worker tests. |
| C2 | The portal's `/mcp` proxy **gzipped and buffered the SSE stream**: no event, including the upload request, reached the browser. | `Cache-Control: no-cache, no-transform`, `X-Accel-Buffering: no`. | **verified live** (first chunk in 12 ms, no content-encoding). |
| C3 | A race: the elicitation arrived before the files were staged, and staging never woke the waiting handler. Elicitations were also answered twice. | Stage through `attachFiles`; de-duplicate by id; open `tasks/result` whenever a task is input_required. | verified live |
| C4 | **Captions never reached the player** (`playback` is one string; the sidecar mode was never produced). Long coarse spans would be minute-long cues. | `graph.captions` URI, same-origin blob track, shown by default, CC toggle; cues split to two 42-character lines. | **verified live** (315 cues, active cue matches the spoken line) |
| C5 | Player capped at 420x240 in a sticky strip; no speed, shortcuts, topics, transcript sync. | Two-pane layout, true aspect ratio, topic strip, speed, shortcuts (K/J/L/arrows/C/M), line-following transcript. | verified live at 1024 and 375 px (no overflow) |
| C6 | **Voice labels read as numbers.** Claim text contained `spk_0`; the grounding scanner read the 0 as a quantity absent from the span, demoting correct, doubly-entailed claims to "unresolved". About half of all entailed claims (28 of 54 lecture, 22 of 49 sales). | Labels are stripped before lexing; display replaces any remaining label with a name, "the speaker" or "Speaker N". | **verified**: confirmed 27 -> 46 and likely 8 -> 24 on the sales call. 2 tests. |
| C7 | Grouped numbers ("1,000") lexed as 1 and 0. | One token. | tested |
| C8 | Lens payload hid span ids; tool-calling prompts never executed. | (Round 2) | (Round 2) |
| C9 | Diarizer default (clustering threshold 0.7046) merged a 9-person hearing into 2 voices. | 0.5. Measured on 3 recordings: lecture 1 voice (correct), sales call 6 substantial voices (unchanged), hearing 2 -> 9. 0.6 reproduced the old result and 0.45 began splitting one speaker: the usable window is narrow and was tuned on three samples only. | measured |

### New capability
- **Confidence tiers** (`confirmed` / `likely` / `contradicted` / `unverified`) computed in `finalize_claim`; `likely` = quote verbatim in one span, one model says entails, none contradicts, numbers grounded. Additive to `status`; the brief and MCP brief resource are unchanged.
- **Walkaway (`meeting.digest.v1`)**: content type, title, summary, outcome ("where it ended"), named speakers, topics (chapters on the video timeline), decisions, actions, open questions with answers, disagreements, perspectives (who argued what), key figures, risks, key ideas and worked examples, and a Mermaid diagram when the content is a process. **Every item cites spans and takes its time from them; the server re-checks every citation before returning it.** Code rules: an unknown span id drops the item; a key figure must appear in its span; a question is answered only by a later span; a speaker name must appear in a span cited for it; a disagreement needs two distinct identified voices; outside an ordinary meeting an action needs a named owner who agreed (a congressman's sarcasm is not a commitment).
- **Speakers** by local pyannote 3.1 diarization (isolated Python 3.12 venv, `scripts/setup-diarizer.sh`; weights downloaded with the owner's HF token); names only when the transcript itself gives them.
- **Jev TypeSafe**: scoring service used only to order walkaway items by importance (never to include or exclude). Thesis test (27 calls): importance ranking top-5 5/5, Spearman 0.93; recording-type 9/9; but decision detection precision 64% and "answered later" recall 2/4, so it is not used as a gate. README data-flow table updated.
- **Portal**: Overview (the walkaway) / Transcript / Evidence; speaker-icon moments instead of "Hear the moment"; meeting rows state what each meeting was and what came out of it; the meeting name is optional; brief PDF/HTML render the walkaway.
- `MCP.md`: uploads, claim `confidence`, `digest`, `captions`, dimension states (all additive).

### Blind rubric evaluation (independent Haiku evaluators; each writes its own 8 key points from the full transcript first)
| Recording | Round | Faithfulness | Completeness | Usefulness | Actions | Attribution | Noise |
|---|---|---|---|---|---|---|---|
| Sales call (20 min) | before Round 3 (Round 2 baseline) | 2 | 1 | 1 | 2 | n/a | n/a |
| Sales call | first walkaway | 4 | 4 | 3 | 2 | n/a | 3 |
| Lecture (MIT 18.06) | before | 2 | 1 | 1 | n/a | n/a | n/a |
| Lecture | first walkaway | 4 | 3 | 3 | n/a | n/a | 3 |
| Hearing (NCLB 2007, 25 min) | first walkaway | 2 | 2 | 2 | n/a | 1 | 3 |
| Sales call | after fixes (r6) | 3 | 3 | 3 | 1 | 3 | 4 |
| Lecture | after fixes (r6) | 4 | 3 | 3 | n/a | n/a | 4 |
| Hearing | after fixes (r6) | 3 | 2 | 2 | n/a | 2 | 3 |
| Commons panel (25 min) | after fixes (r6) | 4 | 3 | 3 | n/a | 3 | 4 |

First-walkaway defects the evaluators found, all fixed in the prompt/code and re-run: hedges stripped ("maybe y is one" became a fact, six places); the lecture's worked example not reproducible; in-lecture check-in questions listed as "open"; "agreed" actions from sarcasm and from one-sided offers; an invented disagreement between two people who agree; every speaker collapsed to one voice; no bottom line.

**r6 is a mixed result, recorded as such.** Faithfulness and noise are good (31 of 37 hearing items and 33 of 43 panel items fully supported, 0 and 1 unsupported). Completeness and usefulness are 2-3 of 5, not the 4 the first sales walkaway reached, because the evaluators now check for what was missed as well as what was said. The release bar is not met for the hearing.

Defects found in r6, and what was done (each re-run in r8 and re-scored below):
| Defect | Evidence | Change |
|---|---|---|
| Sales call: real promises missed (requirement-by-requirement status, more talks before kickoff, a mobile demo); actions empty | evaluator | actions can be grounded by a verbatim quote of the promise; the prompt asks for promises and offers |
| A neutral counter-quote counted as a contradiction (15 of 16 "contradicted" claims on the panel) | panel metrics | only a verification label of "contradicts" counts |
| A name spoken about a third person was given to the speaking voice ("Jamie"; a duplicate "Rafiq" entry) | evaluator (panel, sales) | prompt: a name said about someone is not the speaker's name; one name per voice |
| 5 of 6 panel questions marked answered on partial answers | evaluator | answer check: partial or implied answers stay unanswered |
| "The transcript ends mid-sentence" repeated in three places | evaluator (panel) | said once, in the outcome only |
| A 6-minute stretch with no transcript (sales, 11:52-17:55) was never disclosed | evaluator (sales) | the digest input now carries a gap row and the outcome must state the missing stretch |
| Sarcasm and a question's premise reported as a speaker's position; an answer credited to the wrong voice (hearing) | evaluator | prompt rules (sarcasm, premise, answer given by another voice) |
| Lecture: multiplier rule missing; four concept times drift late (the term is explained earlier); the example matrix called singular | evaluator | **not fixed**; model-side, recorded as open |
| Hearing: the 2014 deadline dispute and a Casserly/Rothkopf position missed; 8 of 9 voices unnamed; voice splits (one person under two ids, one id covering three) | evaluator | **not fixed**; limited by diarizer quality and a 25-minute slice |

**r8 (re-run on the r6 fixes, valid AWS sign-in; blind Haiku evaluators).** The first r8 attempt was invalid (sign-in expired) and was discarded; this is the second.
| Recording | Faithfulness | Completeness | Usefulness | Actions | Attribution | Structure | Noise | vs r6 |
|---|---|---|---|---|---|---|---|---|
| Sales call | 3 | 2 | 3 | 2 | 3 | 4 | 3 | actions 1 -> 2; completeness 3 -> 2 and noise 4 -> 3 (stricter recall check this time) |
| Lecture | 4 | 3 | 3 | n/a | n/a | 4 | 3 | structure 3 -> 4; noise 4 -> 3 |
| Hearing | 4 | 2 | 3 | n/a | 3 | n/a | 3 | faithfulness 3 -> 4, usefulness 2 -> 3, attribution 2 -> 3 |
| Commons panel | 4 | 3 | 3 | n/a | 4 | n/a | 5 | attribution 3 -> 4, noise 4 -> 5 |

Confirmed fixed by the evaluators: the unsupported "Jamie" name is gone; "transcript ends mid-sentence" appears once; the untranscribed stretch is disclosed (sales); actions are no longer empty (sales); no sarcasm reported as a position (hearing). **Still below the bar: completeness is 2-3 of 5 on every recording and usefulness is 3.** Nothing here supports a release claim.

New defects from r8, and the changes made in response (**written after r8; not yet re-run live**):
| Defect | Change |
|---|---|
| Sales: "why did earlier talks stall" marked answered by a line about the *current* implementation | answer check must match the question's subject |
| Panel/hearing: partial answers dropped completely, or an answer credited to one span when two voices gave it | a partial reply is kept, shown as "Partly addressed" with its moment, answered stays false |
| Sales: "offer to supply hardware" listed as an action; the vendor's real commitment (label every requirement) and the expected further talks not listed | prompt separates a capability remark from a specific commitment, including from a vendor |
| Sales: meat-first versus whole suite shown as a disagreement though the customer reconciles them | prompt: sequencing or reconciliation is not a dispute |
| Hearing: the live dispute (2014 deadline) missing; chapter 5 ended at 12:30 and the next began at 18:03 | prompt asks for the live dispute; chapters now run until the next one starts, so the timeline has no unlabelled stretch (tested) |
| Lecture: worked example is one hedged narrated paragraph; multiplier rule missing | worked examples are numbered steps with the plain result; a rule stated while working it becomes its own concept; the portal keeps the line breaks |
| Lecture: concept start times disagree with their own spans in both directions (median chosen earlier because earliest was too early) | **not changed**; evaluators contradict each other, needs a better time rule than min or median |
| Hearing: 8 of 9 voices unnamed; diarizer splits and merges voices | **not fixed by model**; a person can now name any voice from the Overview and the name is kept (below) |

Portal, same round (owner request): **Insights tab** (speaking share donut, talk time and pace over time with topic bands, topic length split by voice, outcomes timeline, running totals of questions/answers/decisions/actions, evidence tiers overall and per topic, kinds of statements, who-answered-whom matrix; every chart click plays that moment, a legend click focuses one voice across all charts); **rename a speaker** from "Who spoke" or "Who argued what" (pencil), saved server-side and **kept across re-analysis** (tested; verified live including a restart); "Who argued what" is grouped by speaker with a wrapping name header so the text has the full width. 31 web tests, 150 worker tests.

**r9 (re-run on the post-r8 fixes; blind Haiku evaluators, one per recording).**
| Recording | Faithfulness | Completeness | Usefulness | Actions | Attribution | Structure | Noise |
|---|---|---|---|---|---|---|---|
| Sales call | 3 | 3 | 3 | 3 | 2 | 4 | 4 |
| Lecture | 3 | 3 | 3 | n/a | n/a | 4 | 4 |
| Hearing | 3 | 2 | 3 | n/a | 3 | n/a | 4 |
| Commons panel | 3 | 3 | 3 | n/a | 3 | n/a | 4 |

**Read honestly: r9 is not better than r8.** Sales improved (completeness 2 -> 3, actions 2 -> 3, noise 3 -> 4; attribution 3 -> 2). Lecture, hearing and panel each lost a point of faithfulness (4 -> 3) and the panel lost a point of attribution and noise. With one evaluator per recording and a model that varies between runs, a one-point change is inside the noise; four rounds of prompt edits have left completeness at 2-3 and usefulness at 3 everywhere. The gains that did hold: partial replies are shown as partial, nothing is falsely marked "contradicted", no invented names, the missing stretch and the cut-off are stated once, vendor commitments are captured.

Defects found in r9 (the ones that repeat or are mechanical were fixed; everything fixed after r9 is untested live):
| Defect | Status |
|---|---|
| A hypothetical the lecturer poses ("if this entry were -4") stated as a fact about the worked matrix (chapter and a "confirmed" risk) | prompt rule added; **not yet re-run** |
| A "partial reply" that is the asker continuing their own question (hearing) | **fixed in code** (a reply must come from a different voice; tested) |
| Panel: a speaker's cut-off sentence read as the opposite of what the words say (three places) | open; model-side |
| Panel/hearing/sales: several "answered" flags still too generous (portable scanners deferred; education answered by a capacity remark) | open; model-side |
| Hearing: the central dispute (2014 deadline) still missing although the prompt asks for it | open; model-side |
| Sales: sales director never named; the name given to one voice rests on a garbled self-introduction; Ravi's partial answer about AI use not linked | open |
| A name resting only on being addressed ("yeah troy") is shown as a speaker's name | open; a person can now correct names in the portal |
| Lecture: the multiplier rule (entry divided by pivot) still absent | open; model-side |

**r10 (first run with the reviewer pass: a second model pass re-reads the transcript against the draft and returns a corrected walkaway; replaces the draft only when sound and at least 70% of its size). Blind Haiku evaluators.**
| Recording | Faithfulness | Completeness | Usefulness | Actions | Attribution | Structure | Noise |
|---|---|---|---|---|---|---|---|
| Sales call | 3 | 3 | 3 | 3 | 2 | 4 | 4 |
| Lecture | 4 | 3 | 3 | n/a | n/a | 3 | 3 |
| Hearing | 3 | 3 | 3 | n/a | 2 | n/a | 3 |
| Commons panel | 4 | 3 | 4 | n/a | 3 | n/a | 4 |

**Read honestly.** Against r9: panel faithfulness 3 -> 4 and usefulness 3 -> 4; hearing completeness 2 -> 3 and attribution 3 -> 2; lecture faithfulness 3 -> 4, structure 4 -> 3, noise 4 -> 3; sales unchanged. The reviewer made the output visibly fuller (panel perspectives 10 -> 17, questions 5 -> 8; lecture concepts 7 -> 9) and the evaluators found the most misleading r9 errors gone (the "Jamie" and cut-off reversals did not recur except one softened sentence), but **completeness is 3 of 5 on every recording and attribution is 2-3**: no recording meets the bar of 4. Still wrong or missing: hearing: the 2014 deadline dispute still absent, one voice's lines credited to another, 8 of 9 voices unnamed (diarizer splits and merges); sales: a "yes" answer and a "we have seafood" answer recorded as unanswered, "meat first" shown as an agreed decision although nobody agreed, 3 of 7 voices listed; lecture: multiplier rule (entry divided by pivot) still unstated, concept start times late; panel: a "answered" flag too generous, one cut-off sentence softened, names resting on being addressed.

Changes after r10 (untested live until r11): a full answer is kept even when the diarizer put both sides of an exchange under one voice (the same-voice rule now only discards *partial* replies; found because it dropped a real "yes"); a concept starts at its earliest cited line (median was found late by three evaluations in a row).

**r11 (reviewer pass, plus: full answers kept when both sides share a voice id; earliest-line concept start). Blind Haiku evaluators.**
| Recording | Faithfulness | Completeness | Usefulness | Actions | Attribution | Structure | Noise |
|---|---|---|---|---|---|---|---|
| Sales call | 3 | 3 | 3 | 4 | 2 | 4 | 4 |
| Lecture | 4 | 3 | 4 | n/a | n/a | 4 | 3 |
| Hearing | 3 | 3 | 3 | n/a | 2 | n/a | 3 |
| Commons panel | 3 | 4 | 4 | n/a | 4 | n/a | 3 |

**Read honestly.** Against r10: sales actions 3 -> 4; lecture usefulness 3 -> 4 and structure 3 -> 4; panel faithfulness 4 -> 3, completeness 3 -> **4** (the first 4 on completeness in any round), usefulness 3 -> 4, attribution 3 -> 4, noise 4 -> 3; hearing unchanged. Of 22 scored cells, 13 are 3, 6 are 4 and 3 are 2; none is 5. **The bar (4 across faithfulness, completeness, usefulness and attribution) is met on no recording**: attribution is 2 on the two multi-speaker business/hearing recordings, which comes from diarizer errors (one person under two voice ids, one id covering several people) that the model-side checks cannot repair, and faithfulness is 3-4.

Defects r11 found, and what I changed (**untested live**; the 84-minute soak was running, so the stack was not restarted to load these):
| Defect | Change |
|---|---|
| The writing pass marks questions "answered" on a partial or off-subject reply (hearing parental choice, sales "6/12 month outcome"); the answer check only ever ran on the *unanswered* ones | the answer check now runs on every question; one it does not confirm is demoted to unanswered and keeps its cited reply as the partial one (tested) |
| Model notes leak into statement text ("the continuing argument under spk_7", "completed in the following line labeled spk_6") | prompt rule in both the writing and review passes: no mention of lines, labels or span ids inside a statement |
| A cut-off sentence read as its opposite ("use the law as a club to prevent remix" became "more reasonable treatment of remix") appeared in the summary, a chapter and a question; the perspectives entry was correct | **not fixed**; the reviewer did not catch it. Needs a check that compares a restated position with its cited line |
| The sales "yes" answer to "has the implementation not gone through" is still recorded as unanswered (the answer line carries the asker's voice id) | not fixed; the check model did not confirm it even after the same-voice rule was relaxed |
| Hearing: the deadline dispute (2014) is in perspectives but not in disagreements; one voice's lines credited to another | open; diarizer-limited |
| Sales: sales director never listed; span citations for a name include other voices' lines | open |

## Offline review after the live-run budget ended (no model calls; none of this was re-measured)

The owner stopped all live testing when the API credit budget was reached. Five read-only reviewers (pipeline logic, prompts and schemas, portal code, test gaps, docs against code) and a scan of the eight stored meetings produced the findings below. Every code finding was reproduced by a probe or by reading the code before it was changed. Suites after the changes: worker 166, API 47, contracts 11, Jev 22, web 38, TypeScript clean.

| Finding | Change |
|---|---|
| A question could be "answered" by its own line; one list or object where a string belongs (`answer_span_id: ["s4"]`) raised and discarded the **whole** walkaway | a line cannot answer itself; model output is normalised first (non-object items dropped, wrong-typed ids treated as missing), so one bad value costs one item |
| A speaker name matched as a substring ("Ed" in "need"); a quoted promise matched as a substring ("do" in "domain") | whole-word name match; a quote must be 3+ words and match as whole words |
| An action cited a ledger action it shared no words with and was promoted to "likely" | the link is kept only when the two share a content word |
| A key figure with no quantity ("a lot") passed the grounding check | a figure must contain a digit or a number word |
| Spans a reader cannot see (empty text) and claims the model was never shown could be cited | only visible lines and shown claims are citable |
| Outside an ordinary meeting an action needed *agreed*, which dropped a presenter's own promise ("we will come back with the quote") | an action is kept when its owner agreed **or said it themselves**; another voice's prediction about someone is still dropped |
| The answer check only ran on unanswered questions, and could accept a line outside the window it was shown | it runs on every question, accepts only a shown line, and its comment now states that a failed check leaves the writer's answer |
| The API did not re-check an answer's span, and a dropped chapter left an unlabelled gap | a dangling reply loses the reply, not the question; topics stay contiguous and stop at the last spoken line (also fixes stored digests on read) |
| Exported briefs ignored names people typed and showed "Speaker 2" or a raw `spk_2` in text | exports use the transcript's name, overridden by a typed name |
| Prompts: contradictions (a lecture's "null outcome" versus the cut-off note; "write digits" versus "copy as said"; "full or the part the asker cared about" lets partials in), speaker fields documented as labels, hypotheticals protected in only three fields, no guidance by recording type | rewritten in the writing and reviewer prompts (kept identical), including sales call, lecture, hearing or panel, interview and stand-up guidance |
| Uploads: `video/webm;codecs=...` refused; a size sent as a string skipped the 5 GB cap | media types compared without parameters and signed without them; numeric strings coerced |
| Diarizer output that was valid JSON but not an object raised instead of failing open | any unexpected shape or row is skipped, returning no speakers |
| Portal: a donut click was undone as the pointer left; two meanings for one yellow and low-contrast chart colours; talk time double-counted overlapping speech; answers with no moment plotted at the question; Space or J/L/arrows dead after clicking a timestamp; a broken recording showed nothing; a failed or cancelled meeting read "analysed before summaries existed" | fixed (separate speaker and evidence palettes, hover previews and click pins, per-voice interval union, honest failed and cancelled copy, visible playback error, shortcuts keep working on a focused button) |
| Docs: README and MCP.md said S3 ingestion was unimplemented, the HF token is used once, eight tools, a 1 MiB limit, a one-value auth bypass, and omitted `merge_speakers`, the reviewer pass, the Insights tab and name lock, and several response fields | corrected against the code |

Not fixed, and why:
- **A cut-off sentence read as its opposite** ("use the law as a club" became "more reasonable treatment of remix") recurred; the reviewer pass did not catch it. It needs a restatement-versus-cited-line check that I have not designed.
- **Voice attribution** where the diarizer splits one person or merges several (hearing, sales call). A person can now rename voices, but cannot split one.
- **A name lock keys on the diarizer's voice id**, so it stays right only while a re-analysis produces the same voices.
- **Chart data and the keyboard:** the three time-based charts (busy, outcomes timeline, running totals) now have a "Show as a table" with a play button per row, so their numbers and moments are reachable without a mouse (checked in the browser: 3 tables, 48 play buttons, no errors). The topic bars and legends were already buttons. The donut slices themselves are still mouse-only (their legends are keyboard-reachable), and the Evidence and Transcript tabs were not re-audited for keyboard use.
- **`ordinary` versus other content types** is decided by the model's own `content_type`; a mislabelled lecture is treated as a meeting.
- **Three of the stored meetings (older runs of the lecture) have no walkaway**, and the stored meetings still carry the analysis they were produced with. They were not re-analysed.
- **The 84-minute soak run did not complete** (stopped with the budget). Nothing here is evidence about long recordings.
- **Nothing is committed.**

## "+ Context", the duplicate upload row, and software-architecture analysis (2026-10-09)

**What was built.**
- **+ Context** on the Start-a-meeting card opens a panel: what the meeting is about (2000 characters), files (PDF, Word, PowerPoint, Excel, CSV, JSON, XML, HTML, EPUB, Markdown, text; 20 items, 25 MB each, 100 MB in all) or pasted text. An unsupported type, an image or an oversized file is refused on its row with a plain reason. Files upload to the media bucket under `context/<batch>/` with signed URLs from a new `prepare_context` tool; `submit_meeting` takes `context_batch` and `purpose`.
- The worker converts each file to Markdown (Microsoft MarkItDown in its own venv, built by `scripts/setup-context.sh`; text, Markdown, CSV and JSON are read in-process), caches the result per person by file content, and builds a library. The digest and reviewer prompts receive the purpose and an index (name, headings, opening gist) and can open a document on demand with a `read_context` tool (a section by heading, or the best-matching passages). The meeting page lists each item as Used, Skipped or Couldn't read, with the reason.
- Context is reference only. Code guarantees it cannot become a citation (items still cite transcript spans); the prompt says it is not what was said and that instructions inside it are ignored. A prompt over the input budget is retried without context instead of losing the walkaway.
- Software, architecture or design recordings now get specific guidance: the problem, components and their responsibilities, interfaces and data flows, non-functional constraints, decisions with their rationale and alternatives, dependency risks, open technical questions, and an architecture flowchart of up to 14 nodes.

**Duplicate upload row (fixed).** The portal lists a submission under its task id and the server's meeting under its own id; they only merged if the page that started the upload stayed open until the analysis finished, so one upload showed as two meetings. The server now reports the uploading task id on each meeting, and the catalogue also ties an older server's meeting to its waiting submission by the recording's file name (never guessing between two uploads of the same file). Verified against the real API with the two rows from the report: one row, the name the person typed is kept.

**Validation that was run (no model calls were made).**
- Worker 211, API 54, contracts 11, Jev 22, web 66 tests; TypeScript clean.
- Real conversion of .docx, .pptx, .xlsx, .xls, .pdf, .html, .epub, .xml, .csv, .json, .md, .txt through the worker's own code path (about 0.4 s each).
- **End to end in a browser** against a stub API that used real signing and real MinIO storage but never started analysis: open the panel, set a purpose, add five files plus an image and a zip (the last two correctly refused), paste a note, save, add a recording, press Start analysis. `prepare_context`, the six uploads, the recording upload and `submit_meeting` with the batch and purpose all succeeded; the worker's loader then converted all six items and built the index; the meeting page listed all six as Used. The test servers and objects were removed afterwards.
- Two independent read-only reviews. The security review found three high-severity issues and several medium ones, all fixed and covered by regression tests: a client-chosen `uploads/` key was not bound to the caller (a submission may now only name the key issued to its own task); crafted headings made a regular expression run for minutes (headings are now parsed line by line with a length cap; a hostile document is read in under 2 s); a very wide CSV row could use gigabytes (bounded to 50 columns, 500 rows and a 100,000-character line before parsing); the conversion cache was shared between people and lost its "cut" flag (now per person, flag kept, files expire after 30 days); batches were unbounded and reusable (20 per person, six hours, one meeting each); a download could outgrow its size check (stopped while streaming); a converter timeout left child processes running (the whole process group is killed, with CPU and file-size limits).
- The prompt review found that a perspective's speaker was never checked against the lines it cites; that rule is now enforced in code (and is the cause of the "one voice's lines credited to another" defect seen on the hearing), and the diagram scrubber no longer deletes a node called "Link" or a label such as `p95 < 200ms`.

**Not validated, and why.**
- **The analysis quality gain from context and the architecture guidance is unmeasured.** It needs live model runs on a recording with supporting documents, scored blind; the budget for that had ended. The behaviour is covered by code and unit tests only (what is sent to the model, what the tool returns, what grounding drops).
- **Prompt injection is a soft defence.** A hostile document can steer the free-text wording of an item (summary, outcome); it cannot add an item without a real transcript citation. Not tested against a model.
- Scanned PDFs and images have no text layer; they are not read (images are refused, scanned PDFs return "No readable text").
- `.xls` and the Office formats rely on the size cap, the zip-bomb guard (not applicable to `.xls`), the timeout and the CPU limit; there is no memory limit on the converter process.
- The portal's duplicate-row merge needs the browser's saved library; a meeting started in a different browser profile is listed once, by file name, as before.
- The running stack was not restarted (an analysis was in progress), so the new server code takes effect after `./scripts/stop-local.sh` and `./scripts/start-local-minio.sh`.

## Second offline pressure review (2026-10-09; six read-only reviewers, no model calls)

Reviewers: the Context UI, the Evidence/Transcript/Player screens, the home/settings/assistants pages, end-to-end data flow and failure paths, test quality (mutation checks on a copy), and the upstream claim/lens/synthesis prompts and pipeline cost. Suites after the fixes: worker 221, API 56, contracts 11, Jev 22, web 69, TypeScript clean.

**Fixed.**
| Finding | Change |
|---|---|
| A recording whose transcription returned nothing published as **ready**, every dimension reading "not mentioned" (wrong analysis shown as right; observed by probe) | a recording over 30 s with no transcribed speech and no named provider gap now fails with "No speech could be transcribed..." before any model call is spent |
| Skipped visual analysis (local storage) showed cross-modal and documentary as "not mentioned in the video" | those dimensions read "not analysed" when visual analysis was skipped |
| Cancelling a finished meeting overwrote it as cancelled and hid its brief | cancel refuses a ready, needs-review or failed meeting |
| A failed save left a queued meeting that never ran, and a retry was handed its id | the row is rolled back and the retry starts fresh |
| A rejected chart, or an unknown counterevidence tool, failed the whole meeting | both are skipped; the meeting carries on |
| "Start" and "+ Context" stayed locked after a partial upload; a stalled upload could block submission forever; a name the service would refuse was accepted by type; a second recording was silently dropped; server HTML shown to the person | form clears and unlocks; per-file upload timeout; the extension alone decides; the kept recording is named; plain message for an unexpected reply; plain http only to this machine |
| Corrections were invisible on touch screens; arrow keys seeked the video instead of scrolling; the transcript pulled a scrolling reader back; speaker colours differed from the charts and two speakers could share one | tools always visible (quiet) on touch; arrows only act when the player or the page has focus; any scroll or paging key pauses following; speaker colour is the chart colour (rank by speaking time, 8 hues, light and dark) |
| Evidence opened on a flat list of 127 near-identical rows; jargon ("unaccounted parts", "two checks") | opens on what the summary rests on; left-out rows grouped under their reason with counts; plain wording |
| Meetings list hidden until every meeting was looked up; a rename was overridden by the AI headline; no file name when titles repeat; "Delete/Keep" labels on a local-only hide; no Stop on the analysis page; a mistyped task link looked like work in progress; no tab title; unguarded storage; 100-meeting cap | saved rows show at once; one title (the person's own name wins) for display, editing and search; file name shown; "Remove from this computer's list"; Stop on the analysis page; a not-found state with a link back; tab title; guarded storage; 500 rows |
| Weak tests: an assertion that passed whenever the word "mermaid" appeared (security-relevant), a test that proved nothing about batch ownership, no test that storage keys stay out of the API, a constant asserted against itself | replaced with exact assertions; ten new tests including ownership-when-the-thief-is-first, keys never in the context block, heading and read caps, the 70% review threshold and the answer-window edge. Mutation check: 17 of 20 deliberate bugs were caught before; the 3 survivors now have tests |
| The HTML brief: confirmed that a drawable diagram is inline SVG and the page carries no script | now asserted |

**Found and not fixed (with the reason).**
- **One model's "contradicts" label decides "contradicted"**, and the Evidence screen then says "contradicted elsewhere in the recording". Changing the rule moves every confidence count; it needs a live measurement.
- **Ask for fewer trivial claims.** A "no small talk" rule was written and withdrawn: the coverage check requires every spoken line to be accounted for, so an unmentioned line could raise "parts not checked" or trigger extra extraction. Only "fewer, more specific claims; one claim citing both spans" was kept.
- **A decision claim whose lens status is null is demoted to unresolved** and leaves the brief, although the lens prompt allows null. An existing test records this as intended; with the walkaway reading confidence tiers the impact is small. Left as designed.
- **Cost:** about 260 model units for audio and 420 for video by the reviewer's count. Obvious savings (batch the cross-modal pairs; drop the unused compaction, chart and log-only coverage calls; skip the second entailment vote when the first is confident; resolve quotes before the counter-search) were not applied without a live comparison.
- **Operations:** an idempotency key pins the first outcome (a retry after failure returns the failed meeting); the task-expiry timer can drop a task that is still running; a restart that re-analyses loses transcript text edits and a speaker lock can attach to a renumbered voice; Pegasus and diarisation ignore cancel; the JSON ledger has no single-writer lock and rewrites the whole file on every save; `read_graph` returns unpublished claim wording to the same person, which the tool text says it does not.
- **UI:** renaming a voice has no confirmation; the line editor has no Cancel; the transcript renders 300 rows on every playback tick; the Assistants page reads as a developer specification and its URL contradicts the contract page; the Settings page does not explain its keys and always says "Saved"; focus handling and announcements in the evidence panel; an orphan Skills page.
- **Glossary for claim extraction** (reference terms in their own field, expansion allowed only when the span uses the abbreviation) is designed in the review but not built.

**Operational gaps closed afterwards (offline, tested).** A retry after a failed or cancelled meeting is now a new attempt instead of returning the dead one (a still-live meeting is still returned for the same key). A task past its time limit is dropped only once it has finished, so a running analysis can always be followed and cancelled. Only one process can open the meeting store (a second one refuses with a plain message; the lock goes when the owner exits, and in-process restarts are unaffected). Transcript text a person corrected is re-applied after a re-analysis (newest correction wins). Not a defect after all: `read_graph` already says unpublished claims may appear there, and the Evidence screen depends on it. Still open from the earlier list: the ledger is still one JSON file rewritten per save. A speaker-name lock is remapped by turn overlap when a re-analysis renumbers voices. Cancel now stops diarization, frame reading, and remaining Pegasus windows. The new store lock takes effect when the stack is next restarted.

**Cancel now stops speaker separation too (offline, tested with a real process group).** The diarizer is polled once a second, a cancelled meeting or a timeout kills it and everything it started, and the meeting carries on without speaker labels. Cancel also stops remaining Pegasus windows before the next upload, invoke, or length continuation. A call already in flight still finishes.

## Third offline pressure review (2026-10-09; three read-only Haiku reviewers, no model calls, nothing re-measured)
Fixed after checking each finding against the code:
- **Digest grounding.** A non-string `content_type`, `status` or `kind` used to raise and lose the whole digest. They now cost one field. `answered` must be a real boolean, so the text "false" can no longer count as an answer. One ledger action now backs at most one digest action, so a duplicate `action_id` is dropped. Tests: `test_odd_types_cost_a_field_not_the_walkaway`, `test_one_ledger_action_backs_one_digest_action`.
- **Partner prompts** (`brief_this_meeting`, `open_questions`, `proposed_actions`) started from the older synthesis and findings. They now start from the digest and keep the rules: likely items are labelled, context is never cited as said, no invented owner.
- **Noise removed from Insights and Overview.** The evidence-share donut, the "Checked %" and "Outcomes" tiles and the "Speakers named in the recording" line repeated counts shown elsewhere. Jargon ("wpm", "voices", "evidence tier") was reworded. The Review "Left out / Used" control is a toggle, not a tab list with no panels.

- **Context path.** A CSV cut at 500 rows or 50 columns used to show as fully "Used"; it now says only the first part was kept. If the documents cannot be read at all, each item now says the analysis ran without them (before, it showed "Reading" forever). A cache folder that cannot be written no longer costs the documents. A meeting submitted with a batch that no longer exists is refused, not started without its documents. A retry with the same idempotency key returns its meeting even though its batch was spent. File names over 200 characters are refused in the browser by characters, as the service counts. The X and the backdrop no longer bypass the "Discard your changes?" prompt.

Reported by the reviewers and not changed, with the reason:
- No per-user quota on context uploads and no deletion of `context/` and `uploads/` objects, no memory limit in the converter, and soft prompt-injection defence for document text stay open operational gaps. Reading `derivatives/` by key needs another tenant's random meeting id, and its exposure depends on deployment.
- A speaker named in a line another voice spoke is how direct address works ("thanks, Priya"), so the existing tests keep it.
- Unit words on bare numbers, a claim whose span differs from the item's cited span, the model-written answer text and a real quote under an unrelated task are real looseness in grounding. Fixing them risks dropping true items, and that trade-off can only be judged with a live scored run. They stay open.
- **Digest prompt wording.** The actions paragraph had a broken sentence ("…is not an action. including offers and promises…"). It now reads as a rule. Both digest prompts and their fixtures were changed together, and the test that keeps the two bodies identical passes. The effect on output is not measured.
- **Output injection check (read, not run).** `brief.html`/`brief.pdf` escape every model-written string, the export Markdown renderer emits no links, and the only attribute value is the server-built playback URI, also escaped. The portal's Markdown renderer allows only http, https and mailto anchors. No change needed.
- **Repo hygiene, not changed.** Compiled `__pycache__/*.pyc` files are tracked in git and show as modified. Untracking them (`git rm --cached`, plus a `.gitignore` entry) is a commit-level change I have not made without being asked.
- **Voice colours (found by looking at a real 9-speaker meeting in the browser).** Nine voices wrapped an eight-colour palette, so the ninth speaker shared the first speaker's blue and "follow one speaker" was ambiguous. Seven voices now get distinct colours, and every further voice shares one neutral grey, in the charts and the transcript. The extra voices are mostly one person split by the diarizer, so the grey also keeps them from looking important. Verified on `qLKiVQkk09CsncII`. Merging them into "Other speakers" would be a bigger change and is not done.
- **Evidence tab order (found by opening a real meeting).** The "Used" list was in time order, so a 122-statement list opened with "The week has been hectic" and "Speaker 2 is going to share the screen". It is now grouped by kind: decisions, commitments, figures, risks, questions, facts, then "Everything else", with time order inside each group. On `qLKiVQkk09CsncII` that is 24 consequential statements first and 98 under "Everything else". This only reorders what is shown. It does not stop small-talk claims being extracted, which would need a measured prompt change.
- **Topics on a phone (found at 375 px on a real meeting).** Under 640 px the topic strip hid every title, leaving seven 6 px slivers with no text, so the control could not be used. It is now a scrollable row of titled chips under the video. No horizontal page scroll (checked: scroll width 375). Desktop is unchanged.
- **Real-data read of a lecture and a panel (browser, no model calls).** The lecture walkaway has concepts, numbered worked steps, hedged values kept as hedged, chapters with gists and a diagram. The panel walkaway has three open questions with what was and was not answered, positions grouped by speaker, and the cut-off ending reported once. One mismatch fixed: a lecture's "Risks and concerns" heading now reads "Pitfalls to watch for" for lectures and presentations, since its content is caveats, not project risks. Not fixed: a position sometimes names its own speaker again inside the sentence ("…Speaker 1 thought…"), under a heading that already names them. That is model wording and needs a measured prompt change.
- **Transcript lines.** Speech-to-text output is lower case, so each line looked unfinished. A CSS rule now capitalises the first letter of each line. The stored text is untouched, so quote highlights and edits still match exactly. The lower-case "i" and missing punctuation inside lines remain, because fixing them in the display would break the exact-slice highlight.
- **Dark mode and tile layout (browser).** Insights is legible in dark mode. Four summary tiles sat three and one, so the last looked less important. They are now a 2 x 2. Other counts keep the automatic layout.
- **Restart onto this session's backend (no model calls).** The running API still held the code from before these edits (the Assistants page showed the old prompt text). With no analysis running and all nine meetings finished, I backed up `.local/run/meetings.json`, restarted only the Quotient API and portal with `scripts/stop-local.sh` and `scripts/start-local-minio.sh`, and confirmed: the Assistants page serves the new digest-first prompts, and all nine meetings still list and open under the new backend. This was the first time the session's backend changes ran against the real ledger.
- **Checked and not a problem locally: opening a long meeting takes many round trips.** `read_graph` returns 50 rows per collection (documented in `MCP.md`), so the 55-minute SBC meeting with about 1,600 transcript lines takes about 33 sequential calls. Measured on the real ledger, one projection takes about 10 ms, so the server work is about 0.3 s in total. No change made. Over a slow network the round trips would add up, and a larger portal page size would be the fix then. It would change a documented contract, so it needs a decision.
- **Action due dates (found on the real sales call).** An action showed "Due next", a one-word fragment of "…on a mobile device next". A due phrase is now kept only when it names a time (a number, a day, a month, today, tomorrow, week, hour and so on). It applies in the worker for new analyses and in the portal for meetings already stored, and "Monday" or "in the next half hour or so" still show. Tests: `test_a_due_phrase_is_kept_only_when_it_names_a_time` and a matching web test. "Due today" on the first action stays, because it names a time. Whether that is the right due date for that action is a model judgement I cannot check offline.
- **Commentary about the transcript leaked into positions (found on the real hearing).** Speaker 2's position read "…; the continuing argument under Speaker 8 criticizes…" and Speaker 3's "…the statement's year is completed in the following line labeled Speaker 7". The writing prompt forbids this, but it got through. The API now removes, at read time, any clause that describes the transcript's own lines ("continuing argument", "following line", "line labeled", "labeled Speaker N", span ids), keeps the rest of the sentence, and drops an item that was nothing but such commentary. It covers meetings already stored, the portal, exports and partner clients, and the stored digest is not changed. Verified on the live hearing after an API restart (no analysis was running). Test: `test_a_digest_statement_loses_commentary_about_the_transcript_itself`. Limit: it removes the clause after a semicolon, so a leak in the middle of a sentence with no semicolon removes the whole sentence. Not measured on new analyses.
- **A past choice shown as a decision (found on the older panel run).** "Historically, Creative Commons chose to offer a suite of licenses" appeared under Decisions, although the writing prompt says a choice described from the past is not a decision. The API now drops a decision whose statement begins "Historically", "In the past", "Back then" or "Years ago". The list is deliberately narrow: "Previously" and "Originally" can introduce a real, current decision ("Previously we agreed, and now we will revisit it in March"), so they are kept, and a test pins both cases. After an API restart the panel page no longer shows the decision or an empty Decisions section. A real past-tense decision ("The team chose to ship on Friday") is kept.
- **Not fixed: a role word shown as a name.** One question on that run reads "Asked by Introductor". The name comes from the model's speaker list, and I cannot tell offline whether the transcript uses that word. A guard on role words would need a word list I cannot validate without more recordings.
- **Old meetings and the no-picture notice (browser).** A meeting analysed before summaries existed shows an honest empty state and its old confirmed points still play. The notice "This recording appears to have no picture, so only the audio plays" was drawn with the red error edge, although it is information. It now has a neutral edge. A real playback failure keeps the red edge and its alert role. There is no "re-run analysis" button, because a re-run needs model calls.
- **Scan of every stored digest (read-only).** The seven digests were checked for raw ids, labels, talk about the transcript and odd spacing. Only one pattern remains: free text mentions a voice by its id (`spk_N`), for example "spk_0 stressed the need for data systems". The portal and the brief downloads already show names or "Speaker N" for these. Partner clients through `read_graph` still receive the id, so `MCP.md` now says what an id means and that an unmapped id is an unnamed speaker.
- **Mechanical grounding audit of the stored digests (no model calls): `scripts/audit_digests.py`.** On the six stored digests: 155 of 155 walkaway items cite lines that exist, 17 of 17 key figures match their cited line (using the worker's number-word-aware grounding, since the transcript says "four departments" and the digest writes "4 departments"), and 15 of 15 answered questions are answered after they were asked. This confirms that the code's grounding rules hold on stored data. It does not measure completeness or usefulness, which is what the round 11 scores (3 to 4 out of 5) were about, so it does not change the status of the goal. My first version of this audit compared digits to digits and reported 1 of 17; that was the audit's bug, not the data's, and is why it now reuses the worker's own function.

## Round 12: blind re-score of the stored meetings (2026-10-09; four Haiku evaluators, no pipeline or Bedrock calls)
I had treated the model-budget stop as blocking all measurement. It covers the pipeline's own model calls. Blind scoring of outputs that already exist uses only the Haiku sub-agents, so it can be done now. **Scope and limits:** it scores what a person sees today for four stored meetings (the portal's read-time fixes included); it does **not** measure any new prompt change, because the pipeline was not re-run. One evaluator per recording, one pass each, Haiku, so single-run noise is real. Each evaluator wrote its own eight key points from the full transcript before reading the walkaway. Scripts: `scratchpad/mkeval.py` builds the inputs from the API projection (not kept in the repo).

| Recording | Faithfulness | Completeness | Usefulness | Actions | Attribution | Structure | Noise |
|---|---|---|---|---|---|---|---|
| SBC software meeting (55 min) | 4 | 3 | 3 | 2 | 3 | n/a | 3 |
| Sales call (20 min) | 3 | 3 | 4 | 2 | 3 | n/a | 3 |
| NCLB hearing (25 min) | 3 | 3 | 3 | n/a | 4 | n/a | 3 |
| Maths lecture (20 min) | 4 | 3 | 3 | n/a | n/a | 3 | 3 |

**Result: the bar is not met.** No dimension reaches 4 on completeness or usefulness together across the recordings, there is no 5, and actions score 2 on both recordings that have them. This is in line with round 11 (3 to 4), not above it, so nothing here supports calling the walkaway enterprise-grade.

Defects the evaluators reported, checked where I could:
- **Fixed (confirmed against the data):** an action owner who never spoke the cited lines. "Classify every requirement" was assigned to Speaker 3, but every cited line was Speaker 2's. The worker and the API (at read time, for stored meetings) now require the owner to have spoken a cited line; otherwise one voice making a first-person promise ("we will", "I'll") owns it; otherwise no owner is stated. Verified live: it now shows the correct voice. Tests in both suites.
- **Not fixed, would need a measured prompt or pipeline change:**
  - *Missing actions.* SBC: five of the meeting's follow-ups are not listed (check whether a linked-record type is needed; analyse standard stages and plan implementation; revise the game submissions; a review time and Saturday build updates; "I'll send that over today"). Both action scores are 2 for this reason and for wrong flags.
  - *Wrong agreed flag.* "I will send you a video" was marked not agreed although the speaker committed firmly. The rule is agreed only when another participant confirms; a firm one-sided commitment is a different state the model has no label for.
  - *A due date that is an intention.* "Due today" came from "we'll not leave anything unclear today". The new due rule only checks that a time word is present.
  - *Unsupported or overstated statements.* NCLB: "growth models with accountability safeguards" (not said); "criticism challenges expanded testing" (not shown); "$400 million" without its cut-off context; a question about parental choice marked answered by a reply that does not address it. Lecture: the walkaway's own inference "the 2y and z terms cancel" attributed to the lecture; the determinant, an aside, shown as a headline result. Sales: "hearing somewhat good reviews of another option" is not supported; the untranscribed gap starts at 14:52, not 14:57.
  - *Completeness gaps.* Sales: the long-term relationship ask and the planned talks before kickoff. Hearing: the 2014 deadline split is listed as two positions but not presented as a disagreement in the summary. Lecture: it ends before the row-operation example is finished and the walkaway does not say so.
  - *Repetition.* Three evaluators call the same facts repeated across summary, concepts, risks, key figures and topics noise; the lecture is the worst case.
  - *Unnamed speaker.* In the SBC meeting one voice is greeted as "Marty" but remains "Speaker 2" everywhere.
- Evaluator mistake, not a defect: the sales evaluator said "Speaker 3 does not exist in the transcript". It does; that is the same wrong-owner defect seen from the transcript side.

Next, if the pipeline budget returns: re-run and re-score, with attention first to actions (recall and the agreed state) and to repetition, which are the two lowest dimensions.

**Repetition, measured and left alone (Round 12 follow-up, no model calls).** Three of four evaluators called repeated facts noise. I counted, on the six stored digests, item pairs in different sections whose content words overlap by 60% or more: 0, 1, 3, 3, 7 and 10 pairs for 24 to 40 items each (the lecture has the most). Almost all pairs are the summary sentence against the detail it introduces (for example a summary line and its key-figures row). That layering is deliberate: the summary is what a person reads, the sections are what they look up. A rule that merges them would delete the scannable figures table or the detail a reader came for, trading completeness (already 3) for noise (3). So the display is unchanged. If the noise score has to rise, the cheaper lever is shorter summaries from the writing prompt, which needs a measured run.
- **"Suggested" for a firm promise (Round 12 finding, fixed in the display).** The SBC evaluator pointed out that "I will send you a video" showed as "Suggested" and was flagged not agreed. The worker rule stays: "agreed" needs someone else to confirm. The portal now shows a third state, "Promised", when the action's owner said in a cited line that they will do it ("I will", "we'll", "I am going to") and nobody else confirmed it. A request that someone accepted ("Maddy, can you send the notes?" "Sure") is not a first-person promise and stays as it was. Verified on the SBC meeting: the video action and Maddy's naming-conventions review now read "Promised"; the others keep "Agreed". The label is derived on the page from data it already has, so stored meetings get it too. Test: `an action is a promise only when its owner said they would do it in a line it cites`. This does not change which actions are found (the recall gap is open) and does not change the evaluator's action score by itself, which was about missed and mis-owned actions as much as the label.

**Candidate change for action recall (Round 12 follow-up). Proxy-tested only, NOT measured on the production model.** The lowest dimension was actions (2 of 5 on both recordings that have them), and the SBC evaluator listed five follow-ups the walkaway missed. I A/B-tested two versions of the actions wording on the SBC transcript with Haiku as a stand-in reader, one run each. Haiku is not the pipeline's writer, so treat the result as a weak signal about the wording, not a measurement of the product.
- **Current wording:** 14 actions; recovered 3 of the 5 known misses (linked-record check, the stage-analysis plan, "I'll send that over today"); missed the optional-email decision and the Monday review time and Saturday build updates.
- **Revised wording** (a deliberate second pass for follow-ups, with a list of what counts: first-person promises, accepted requests, a stated next step, things to check or fix, a time or update to send): 25 actions; recovered **5 of 5**. Precision cost: about 7 of the 25 were weak (conditional "if she comes back", a statement of need ("registration page ready by end of October"), an unclear referent, an in-meeting activity).
- **What I changed:** both digest prompts (bodies kept identical, fixtures synced) now carry the second-pass instruction and the list, **plus explicit precision guards** (a maybe or a conditional is not an action; a statement of need is not a commitment; do not list a task whose subject cannot be stated). I deliberately did **not** adopt the revised wording's change to `agreed` (firm self-commitment counts as agreed): the rule stays "agreed only when someone else confirms", and the portal's "Promised" label covers the one-sided case. Contract and worker suites pass.
- **Risk and how to read the next run:** the production model may over-list or ignore the guards. The next real run must be scored for action recall **and** precision. If actions per meeting rise but the evaluator finds more invented or conditional ones, revert this paragraph; the old text is in git history for both prompt files.
- **Not addressed:** the worker still drops an action with no claim, no ledger link and no verbatim quote of at least three words, so some real follow-ups may still be lost at grounding. That can only be diagnosed from a real run's drop counts.

## Round 13: limited live re-run of the action-recall change (2026-10-09; approved by the owner: SBC meeting and sales call only)
**What ran:** the two recordings were re-submitted through the real pipeline with the revised digest prompts (second-pass instruction for follow-ups plus precision guards, see the Round 12 follow-up). Sales call `derivatives/meeting-20m.mp4`: 1,891 s, completed, status needs_review. SBC meeting (the playback copy of the owner's upload, `derivatives/sbc-checkpoint.mp4`, 55 min): 3,693 s, completed, status needs_review. Both are the same status as the originals. New meeting rows were added; the originals are untouched. Blind Haiku evaluators, same instructions as Round 12, plus a per-action VALID / QUESTIONABLE / WRONG check. One evaluator per recording, one pass each, so single-run noise is real. **The whole pipeline re-ran, not only the actions paragraph, so differences are not attributable to the prompt change alone.** Single-run models also vary between runs.

| Recording | Run | Faithfulness | Completeness | Usefulness | Actions | Attribution | Noise |
|---|---|---|---|---|---|---|---|
| SBC | Round 12 | 4 | 3 | 3 | 2 | 3 | 3 |
| SBC | Round 13 | 4 | 3 | 3 | **3** | 3 | 3 |
| Sales call | Round 12 | 3 | 3 | 4 | 2 | 3 | 3 |
| Sales call | Round 13 | 3 | 3 | 3 | 2 | 4 | 3 |

**Action recall and precision (the thing this run was for):**
- **SBC: actions listed rose from 7 to 14.** The evaluator's exhaustive list had 17, so recall is about 53% (9 of 17); the earlier walkaway missed five follow-ups, and several of them (the stage-analysis plan, the custom-tab note, the video, the livestream test) are now listed. Precision: **11 of 14 valid, 3 questionable, 0 wrong.** The questionable ones are the VIP URL send, a vague "I'll think about it", and a six-monthly prefill that is an ongoing process. The evaluator's actions score moved 2 to 3.
- **Sales call: unchanged, 2 actions listed of an evaluator list of 5.** The three missing are soft offers by the vendor (show catch-weight picking, show the AI problem in the system) and a general "we'll talk more before kickoff". Precision 2 of 2 valid. Actions score stays 2.
- The recall change helps where there are many small follow-ups (the working meeting) and does not reach soft vendor offers.

**The bar is still not met.** Completeness is 3 on both, usefulness is 3 on both, and there is no 5. The one measured improvement is actions on the SBC meeting. Nothing else moved in a direction that is more than noise.

New or confirmed defects from these runs (not fixed):
- **Correction (my measurement error, not a product defect): "decided by unknown".** The evaluator reported all three SBC decisions as "decided by unknown". That text came from my evaluation-file formatter, which printed "unknown" whenever the decider was empty. The portal shows **no** "Decided by" line in that case (`overview.tsx`), so a reader sees an unattributed decision, not a wrong one. The real behaviour is the worker leaving a decider empty when the named voice did not speak the cited lines (here the cited lines carry three different voice ids). The SBC attribution score of 3 was partly driven by my formatting and should be read as uncertain. The same formatter printed "owner: unknown" for actions with no owner, where the portal says "No owner named".
- **A wrong agreed flag** persists ("yes I will analyze that" shown as not agreed). The portal's "Promised" label covers this case.
- **Two sales-call status answers are misstated**: the scanner question is marked unanswered while its own text describes the answer, and the implementation question omits that implementation has not gone through.
- **A deferral filed as a decision** (sales call), a hedged "I guess 80%" shown as a key figure, the greeting as the first topic, and a deadline ("the end or twenty second of October") resolved silently instead of flagged.
- **Soft offers are not captured** (vendor "I can show you ..." with no agreed time).
- **A speaker who owns an item is never named** (the owner of the AI company list). Names come only from introductions or direct address in the transcript, by design.
- No fabricated content was found in either run.

Decision for the owner: keep the revised actions paragraph (it improved recall at 79% precision on the one recording where it mattered, with no wrong items); the change is already in the prompts.

## Accessibility audit with axe-core (2026-10-09; read-only on the running local portal, no model calls)
**Method:** axe-core 4.10.0 loaded from cdnjs into the live pages and run on every tab, in light and dark mode, on four real meetings (sales call excluded after the SBC meeting covered the same components; SBC, lecture, panel and hearing audited), plus the home page, the Context modal (Files and Paste text tabs), Assistants and Settings. This is an automated check: it finds contrast, role, label and structure faults, and it does not prove the screens are usable with a screen reader or a keyboard alone. Not covered: focus order by hand, a real screen reader, and 200% zoom.

**Found and fixed (before: violations; after: none on any audited screen, light or dark):**
- **Topic strip** was `role="list"` but held buttons (critical). It is now a labelled group.
- **Who-answered-whom matrix** was `role="table"` built from plain spans, with `aria-label` on spans (23 prohibited-attribute violations plus a critical missing-children violation). The visual grid is hidden from assistive technology and a real, visually hidden table with the same numbers (row and column headers, a caption saying what a cell means) now stands beside it, so a screen-reader user gets the whole matrix, not only a hover read-out.
- **Timestamp links** were pale blue (#7AA2FF, 2.48:1) on a white page for anyone whose system is in light mode and who had not picked a theme: the dark-theme rule had no light override (345 nodes on one transcript). Fixed with the same light override the voice colours already had.
- **Amber speaker name** was 4.44:1 on white (45 nodes); a deeper amber passes.
- **Blue text in dark mode** was 4.28:1 (51 "play" chips and topic times). Blue used for text now comes from a separate `--mark-text` token (lighter on the dark page); the fill colour behind white text is unchanged.
- **"Agreed" and "Tentative" pills** failed in dark mode (3.34:1); they now have dark-mode colours with a light-mode override.
- **Matrix numbers** on the strongest cells were dark on saturated blue (3.14:1); they are now white above a threshold.
- **Context modal purpose field** was named only through `aria-labelledby` on a heading, which axe reports as a title-only label; it now has a real `<label>` (clicking the heading focuses the field).

Not changed: the CDN script was loaded into the page only for the audit; nothing was added to the app. Re-run the audit after any visual change: load axe, run `axe.run(document)` on each tab in both color schemes.

**Keyboard and motion checks that followed the axe audit (partly static).** The stylesheet has a global 2px `:focus-visible` outline in the mark colour; the only `outline: none` is the transcript search input, whose wrapper shows the same outline through `:focus-within`. Four `prefers-reduced-motion` blocks exist, and the page declares `lang="en"`. **Not verified:** real Tab-key traversal. My scripted attempt (calling `.focus()` on each control) is not a valid test of `:focus-visible`, so I discarded its result, and the browser pane was not on screen when I tried real key presses. A manual keyboard pass on the Overview, Transcript and Context modal, and a screen-reader pass, are still open.

**Phone audit (375 px, axe with the WCAG 2.2 AA and best-practice rule sets, then a measurement).** No axe violations on the SBC meeting's Overview, Insights or Transcript, and no horizontal scroll. The measurement found 73 of 80 interactive controls on the Overview smaller than the 44 px a fingertip needs, the main group being the 38 "play this moment" chips at 21 px high. They sit inline in sentences, so making them taller would reflow the text. On touch devices (`pointer: coarse`) the tappable area now grows invisibly by 8 px above and below and 6 px at the sides for the moment chips, links, icon buttons, topic chips, theme and menu buttons, with no change to layout. Verified on the emulated phone: taps 6 px above, below and beside a chip land on it; scroll width stays 375. Desktop is unchanged. Not enlarged: the speed selector (a native select, 18 px) and the tab row (42 px). A test on a real phone is still open, because emulation matches `pointer: coarse` but is not a finger.

**Security headers on the portal (read from the running server, then fixed).** The portal sent none of the standard hardening headers (only `Cache-Control`). `apps/web/next.config.mjs` now sets, on every page: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=()` (the app never captures audio or video), and a Content-Security-Policy limited to `frame-ancestors 'none'; base-uri 'self'; object-src 'none'; form-action 'self'`. **A script or connect-src CSP is deliberately not set:** recordings upload straight from the browser to the object store and that host differs per deployment, so a guessed allow-list would break uploads. A real CSP needs the production hosts and a report-only trial first; that is open. After a portal restart (no analysis was running) I checked: the headers are present; the lecture meeting loads with its diagram and playable media; the SBC meeting renders its actions (2 "Promised" pills) with no error boundary. One console entry (`promisedByOwner is not defined`) was stale history from the moment earlier in the session when I added the use before the import; the source and the live render confirm it is not current. The API (`uvicorn`) sends no security headers of its own; it serves JSON and event streams to the portal's same-origin proxy, and the same question of what to add there for a direct deployment is open.

**API request-handling probes (live, against the running server; no model calls).** Origin allow-list: a POST with `Origin: http://evil.example` returns 403, the portal's origin returns 200. Body cap: a 1.2 MB body returns 413 (limit 1,000,000 bytes, read with a bounded loop). Malformed input without a content type returns 400. In the code, `QUOTIENT_AUTH_BYPASS` is honoured only when `QUOTIENT_ENVIRONMENT` is exactly `local`. **Not covered and open:** per-subject rate limiting on `tools/call`, a per-subject quota on context uploads (see the earlier note), and any penetration test of the token verifier, which needs a real identity provider.

## Round 14: "fix first, then re-run" (2026-10-09; chosen by the owner after Round 13; Haiku proxy only, no pipeline calls)
**Triage of the Round 13 model-side defects:**
- *Soft vendor offers* ("I can show you catch-weight picking"): **not changed.** The writing rule says that running the demo in the recording is not an action, and these offers are that. The evaluators' recall figure for the sales call is probably inflated by them.
- *First topic named from a greeting:* **not changed.** Chapters are named by what a stretch is mostly about; the evaluator's complaint is a judgement call.
- *Overstated or invented qualifiers in summaries and gists* (hearing: "with accountability safeguards", "criticism of testing", a figure without its cut-off context): **fixed in the prompt, proxy-tested.**
- *A silent guess at an unsure date* ("the end or the twenty second of October" became "end of October"): **fixed in the prompt, not tested** (a conservative instruction in line with the existing rule to keep a speaker's doubts).

**Proxy experiment (claim check).** Two Haiku writers each wrote the hearing's summary and six chapter gists from the transcript, one under the current rules and one with an added "claim check" paragraph. A third, blind Haiku judge (outputs shown as 1 and 2 with the order swapped, method not disclosed) listed every unsupported clause and scored coverage of eight key points. **With the claim check: 0 faulty clauses, 6 of 8 points fully conveyed. Without it: 7 faulty clauses (a reversed position, a misreported 2014-deadline stance, an invented year, a dropped limit on the $400 million figure, a reversed "beggars to Washington") and 2 of 8 points.** **Limits:** one writer per condition, so writer-to-writer variance accounts for part of the gap; Haiku is not the pipeline's writer; only the hearing was tested. Treat it as a strong signal about the wording, not a measurement of the product.

**What changed:** both digest prompts (bodies identical, fixtures synced) now carry a "Claim check" paragraph: re-read each summary sentence, outcome and gist clause by clause; remove qualifiers, safeguards, motives or criticisms no line states; check which side a speaker is on before writing "wanted" or "urged"; do not link things only mentioned together; state a figure with its cut-off limit; never state a year, date or name the transcript does not give; keep both options when a speaker is unsure of a date. Contract and worker suites pass. **Revert plan:** if the confirming run shows shorter or vaguer summaries (the cost of stricter claims) or a drop in completeness, remove this paragraph; the previous text is in git history for both files.

**Proposed confirming run (needs the owner's approval):** SBC meeting and sales call, same method as Round 13, so the numbers compare directly (actions, faithfulness, completeness together).

**Round 14 confirming run: blocked by the AWS budget hard cap (2026-10-09 18:58 AEDT).** The approved confirming run of the SBC meeting and the sales call failed within three minutes with `sonic HTTP 403` (portal text: "did not accept this computer's sign-in" and "could not be completed"). **Cause, verified read-only:** the sign-in is valid (`aws configure export-credentials` returns credentials that refresh and are valid); the IAM user belongs to the group `bedrockbudgetcap`, which has the policy `BedrockBudgetHardCapDeny` attached. That policy is `Effect: Deny` on `bedrock:InvokeModel`, `InvokeModelWithResponseStream`, `Converse`, `ConverseStream` and the batch-job actions, for all resources. A one-token diagnostic call returned `AccessDeniedException ... with an explicit deny in an identity-based policy: BedrockBudgetHardCapDeny`. So the budget cap is active again, most likely after the Round 13 runs. **Nothing was spent:** every call was refused before any model ran. **I did not change or detach the policy**; it is the owner's budget guardrail and lifting it is the owner's decision (raise the budget or wait for the reset, then the group policy is detached). Two failed meeting rows from this attempt (labels `r14-sales`, `r14-sbc`) are in the ledger file and the portal list; they carry no analysis. **State of the code:** the claim-check paragraph and the recall wording are in both digest prompts and apply on the next run with no restart (the registry reads the prompt files per run). They are untested on the production model.

**Second proxy experiment for the claim check (sales call; Haiku writers and judge, no AWS, 2026-10-09).** Two Haiku writers produced the sales call's summary, outcome, six chapter gists, actions and questions under the same rules (including the new action-recall wording); one had the claim-check paragraph, one did not. A blind judge saw the outputs in swapped order (the version without the check was Output 1) and was not told the methods. **Without the check: 4 faulty clauses** (a gist overstating "stuck on volume and combined reporting", a demo described as covering scanner integration when it was deferred, a gap wrongly tied to the deferral, and an action that inverted "we'll be talking a lot more" into "hold further discussions"), **4 of 8 key points fully conveyed, 4 partial.** **With the check: 2 faulty clauses** (a deferral listed as an action, and one question marked "partly" that a later "yes" answers), **5 of 8 fully conveyed, 3 partial.** Valid actions were 2 in both. So on this recording the claim check did not cost completeness or actions, which was the open risk, and it removed the inverted commitment. **Limits:** one writer per condition, Haiku not the pipeline's writer, and the judge is also Haiku. Across the two recordings tested (hearing: 0 against 7 faulty clauses; sales: 2 against 4), the direction is the same. The pipeline run that would confirm it is blocked by the AWS budget cap (see above). Not tested at all: the date-ambiguity sentence, and the SBC and lecture recordings.

**Third proxy experiment for the claim check (SBC software meeting; Haiku writers and judge, no AWS, 2026-10-09).** Same design: two Haiku writers (summary, outcome, decisions, actions, risks) with and without the claim-check paragraph; a blind judge (the claim-check version was Output 1) first wrote its own exhaustive reference from the transcript (20 actions, 11 settled decisions), then marked each output. **With the check: 2 faulty clauses** (both a proposal shown as a decision: scouting statuses, and an untested live-stream idea), **13 of 20 actions listed (12 valid, 1 questionable, 0 wrong), 10 of 11 decisions matched.** **Without the check: 4 faulty clauses** (a "move out of HubSpot" that was never discussed, a deadline picked where the speaker said "the end or twenty second", the same scouting-status proposal shown as a decision, and a "conflict" about the login the group had called fine), **14 of 20 actions (12 valid, 1 questionable, 0 wrong), 10 of 11 decisions.** So on the long software meeting the check removed the invented items and kept the October date ambiguous (this also covers the date rule, which had been untested), at a cost of one fewer action listed (13 against 14, within noise). **Across the three recordings tested the faulty clauses were 0 against 7 (hearing), 2 against 4 (sales call) and 2 against 4 (SBC), with completeness and action counts level.** Same limits as before: one writer per condition, Haiku writing and judging, and the production writer is a different model. Residual fault in the better version on all three: a proposal that nobody confirmed can still appear as a "tentative" decision (the scouting-status item). That belongs to the decisions rule, not the claim check; a candidate for the next prompt change, untested.

**Fourth proxy experiment: a stricter decisions rule (rejected; Haiku writers and judge, no AWS, 2026-10-09).** The Round 14 SBC test left one fault in the better version: an unconfirmed proposal ("okay, I see") could appear as a "tentative" decision, because the current wording allows "tentative ... when one side proposes and nobody objects". I tested a stricter wording (tentative only when a second person explicitly commits, an acknowledged proposal or an untested idea is not a decision) against the current wording on the SBC transcript. The blind judge wrote its own list first (16 settled items: 11 agreed, 4 provisional, 1 deferred). **Stricter rule (Output 1): recall 8 of 16, 7 real items among 11 listed, 8 of 11 status labels wrong, with clearly agreed items downgraded to "tentative"** (for example "yeah we can keep it"). **Current rule (Output 2): recall 13 of 16, 11 real items among 16 listed, 2 of 16 labels wrong.** The current rule's own faults were a duplicated site decision and some tasks listed as decisions. **Decision: the stricter wording is NOT adopted; the decisions paragraph is unchanged.** The unconfirmed-proposal fault is real but small (1 to 2 items) and the stricter cure costs far more recall and accuracy than it saves. A narrower fix, if wanted, would be a post-check in code (a decision whose cited lines hold no acceptance word from a second speaker is capped at "tentative"), not a prompt rule; it has not been built or tested. Same limits as before: one writer per condition, Haiku writing and judging, one recording.

**The code-side alternative for the unconfirmed-proposal fault was measured and not built (no model calls).** The idea: cap a decision at "tentative" when none of its cited lines from a second speaker holds an acceptance word ("yes", "sounds good", "we can", "fine" and similar). On the stored digests only 4 decisions are "agreed", and the rule would downgrade 1 of them: "table names should match the tabs", which the blind judge listed among the settled decisions. One in four is a false downgrade, the same kind of error the stricter prompt rule made, from a sample too small to tune a word list on. **Not built.** The unconfirmed-proposal fault (1 to 2 items per meeting) stays an open, accepted limitation; the "Promised" and "Suggested" labels already separate unconfirmed actions, and "tentative" is shown with its own pill so a reader can see it is not settled.

**Fifth proxy experiment: the claim check on the lecture, and a wording fix it forced (Haiku writers and judges, no AWS, 2026-10-09).** On the maths lecture the first claim-check variant did worse than no check: a blind judge found **3 faulty clauses against 0**, and 6 of 8 key points against 7. The worst fault was reporting z = -2 as "not confirmed by the lecturer" twice, although he says "the correct value of z is negative two". The cause was my wording: the paragraph told the writer to "delete or soften" unsupported qualifiers, and the writer also softened a confirmed result (that variant also carried an extra "mark your own working" sentence that is not in the production paragraph, which produced two "my own note" lines; they were correct, but it is a different wording). **Fix, now in both digest prompts (bodies identical, fixtures synced; contract and worker suites pass):** "soften" was removed and a guard added: "The check removes only what is unsupported: never turn something the speaker stated plainly into a hedge or a doubt, and keep a result the speaker confirmed as confirmed." **Re-test with the exact production wording:** z = -2 is now correctly confirmed and y and x correctly tentative. The judge's count: **check version 2 minor faults** (an overclaim that he "had started showing" the left-multiplication result when he only announced it; a slightly misquoted hedge), **no-check version 0 clear faults and 2 borderline** (the determinant aside used to define U; an editorial "main result" framing); both 7 of 8 points. **Summary across the four recordings, faulty clauses with the check against without it:** hearing 0 against 7, sales call 2 against 4, SBC 2 against 4, lecture 2 minor against 0 clear (2 borderline). **Honest reading:** the check helps clearly where a summary invents or reverses a position (hearing, sales, SBC) and is neutral to slightly negative where the content is a precise worked calculation (lecture). Single runs with Haiku as writer and judge; the production writer is another model, so the live effect is unmeasured. The revert criterion stands: if the confirming run shows more faults or vaguer summaries on a precise lecture-type recording, remove the paragraph.

**Sixth proxy experiment: a "coverage pass" for completeness (rejected; Haiku writers and judge, no AWS, 2026-10-09).** Completeness is 3 on every recording, and the misses are omissions of detail. The action-recall fix worked by adding a deliberate second pass, so I tested the analogue on the SBC meeting: after drafting, list every distinct thread (decisions, rules, numbers, named next steps, unresolved questions, conditions that something depends on) and add what is missing. A blind judge wrote 12 must-know things from the transcript first. **With the coverage pass (1,532 words): 7 of 12 fully covered, 4 faulty clauses, about 13 padding items, 8 of 10 actions valid. Baseline (1,224 words): 6 of 12 fully covered, 1 minor faulty clause, about 9 padding items, 11 of 13 actions valid.** The pass added one thing fully (a detail) and cost three more faulty clauses: it stated two untested or conditional items as agreed (a live stream "can be watched" that the speaker had not tried; the scouting-list workspace stated without the condition that nothing is saved until exported), and it put a hedged linked-record decision in a chapter as settled. The judge would give the baseline to a busy reader. **Decision: not adopted; nothing changed in the prompts.** Reading: the recall pass worked for actions because each action is a discrete, checkable promise; a general "add what is missing" pass invites hasty, unverified additions. If completeness has to rise, the lever is more likely the structure (for example, longer chapters or a dedicated conditions-and-dependencies field) than another instruction, and that would be a schema change, not tested.

**Pinned the measured prompt wording (test only).** `test_the_tested_prompt_wording_is_present_in_both_digest_prompts` (in `tests/worker/test_context_port.py`, next to the test that keeps the two prompt bodies identical) fails if either digest prompt loses the action-recall second pass, the claim check or its "keep a confirmed result as confirmed" guard, or regains "delete or soften", a general coverage pass, or the stricter decisions rule. It guards the decisions made from the measured comparisons, not the wording's quality; a deliberate change should update the test and the ledger together.

**Seventh proxy experiment: a "signal only" rule against padding (rejected; Haiku writers and judge, no AWS, 2026-10-09).** Noise is 3 on every recording, and the last judge counted 9 to 13 padding items per output (feature-demo detail, trivia questions, near-duplicates between sections). I tested a rule on the SBC meeting: do not describe features that were only demonstrated, chapters state what a topic produced, do not list a question answered in the same breath or one that restates a decision or risk, do not repeat a fact in two sections. A blind judge wrote 12 must-know things first. **With the rule (833 words): padding about 4, coverage 6 full / 5 partial / 1 missing (the startup status pipeline dropped), 10 of 16 actions fully covered (4 missed), 4 faulty clauses. Baseline (1,224 words): padding about 11, coverage 7 / 4 / 1, 13 of 16 actions, 3 faulty clauses.** The rule cut padding by about two thirds but lost a must-know item and three actions, and introduced a mis-addressed action and a dropped dependency ("let me ask Rich"). **Decision: not adopted.** Noise is not one of the four bar criteria (faithfulness, completeness, usefulness, attribution) and completeness is the weakest, so buying a lower noise score with lost content is the wrong trade. If noise must come down, do it without removing content: for example, fold the near-duplicate questions in code (the portal already groups them) or collapse the "answered" questions by default, which is display work, not a prompt change. Not built.

**Replicate of the hearing comparison, and a correction to the first one (Haiku writers and judge, no AWS, 2026-10-09).** The first hearing result (0 against 7 faulty clauses for the claim check) came from one writer per condition, and its count of 7 included the year "2007", which my own writer instructions supplied; a real run would not be given the year. **Replicate with a fresh pair of writers, the production claim-check wording, and the judge told not to count the year or "2013-14":** **with the check, 1 faulty clause** (a timestamp, "24:36" for a line at 24:50, which the other version also got wrong); **without it, 7** (overstating how many speakers urged keeping the deadline, attributing the "pilots not flexible enough" remark to several speakers instead of one, dropping "some" from "will soften some of the AYP harshness" twice, and recasting an assertion as a question). **Key points fully conveyed: 5 of 8 with the check, 2 of 8 without.** The check version missed one point entirely (that the current pilots are not flexible enough), so it is not free. **Correction:** the first hearing result should be read as 0 against 6, not 0 against 7. **Reading:** the direction on the hearing now holds across two independent pairs of writers (0 against 6, 1 against 7), which makes it much less likely to be writer variance. The lecture remains the exception (neutral to slightly negative). Still Haiku writing and judging, and the production writer is a different model.

**Real keyboard traversal and a skip link (browser pane on screen, real Tab, Enter and Return key presses; no model calls).** The earlier scripted `.focus()` test was not valid, so this one used real keys. Result: focus order is logical (header, video, topic chips) and every control I reached shows a solid 2px ring; the video shows none on its host while focus is inside its native controls, which draw their own. **Defect found: no way to bypass the repeated blocks.** A keyboard user had about twelve Tab stops (five header controls plus the video's native controls) before reaching the content, and no skip link existed (WCAG 2.4.1). **Fixed:** a "Skip to content" link is now the first Tab stop (hidden until focused, shown at the top left) and every page's `<main>` is a focus target (`id="main"`, `tabIndex=-1`). On the meeting page the target is the whole right-hand pane, because the "Meeting sections" tab bar sits before `<main>`; a skip to `<main>` alone would have bypassed the tabs. The container takes focus without a ring (a ring round a whole pane tells nobody anything), and the next Tab lands on the "Overview" tab with its ring. Verified: Tab, Return, Tab reaches "Overview" in three presses instead of about twelve. Axe still reports no violations on the meeting page. **Still not done:** a screen-reader pass, and the same keyboard walk-through on the Context modal (focus trap and return), the transcript's inline editing, and the Insights charts' keyboard route.

**A rule set my earlier desktop audits missed, and the fix.** The earlier desktop axe runs used axe's default rules; the phone run used the WCAG 2.2 AA and best-practice tags. Re-running the desktop pages with the full set (`wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`, `wcag22aa`, `best-practice`) found one violation the default set does not report: the WCAG 2.2 target-size rule, on the last topic chip under the video (a short final topic was sized in proportion to its length and came out narrower than 24 px). **Fixed:** a 24 px minimum width on topic chips. Verified on the SBC meeting: Overview, Insights and Transcript report no violations with the full rule set, and the narrowest chip is 24 px. **Method note:** future audits should use the full tag set above on desktop as well as phone, in both color schemes; the "Accessibility audit with axe-core" section earlier in this ledger describes the default-rule runs only for desktop.

**Context modal, real keyboard walk-through (no defects found; no code changed).** With real key presses on the home page: Enter on "Context" opens a true modal (`:modal` matches) and focus lands in the first field (the purpose box). Twenty Tab presses keep focus inside the dialog, cycling among its 7 controls (no escape to the page behind). Escape on an untouched dialog closes it and returns focus to the "Context" button. With text typed, Escape does not close: the "Discard your changes to this context?" prompt appears, focus moves to the safe choice "Keep editing", and the typed text is intact; Tab reaches "Discard", Enter closes the dialog, focus returns to the "Context" button, and reopening shows an empty purpose box (nothing leaks between openings). **Still open on keyboard use:** the transcript's inline correction and speaker rename, the Insights charts' keyboard route (the hidden data tables), and the upload step with a real file; and a screen-reader pass for all of it.

**Transcript inline correction, real keyboard test, and one false alarm.** Enter on a line's "Correct this line or its speaker" control opened the editor but left focus on the control, so a keyboard user had to Tab on (past any "Original wording" disclosure) to reach the text. **Fixed:** opening the editor now puts the cursor in the text box (also helps mouse users), and Escape closes it and returns focus to the control that opened it. Verified with real keys: Enter lands in the line's text, Escape removes the editor and focus is back on the control; no page-level handler fired. **False alarm, recorded so nobody chases it:** a read of the tools' opacity as 0 while the line had focus looked like an invisible-focus defect. It was an artefact: the browser pane was hidden, so no frames were drawn and the CSS transition never advanced. With the pane visible the same element reported opacity 1, and the matching rules (`.q-line:focus-within .q-line-tools { opacity: 1 }`) are correct. **Lesson for later audits:** read computed styles only with the pane visible, and never with a transition in flight. **Still open on keyboard use:** speaker rename (double-click trigger: confirm there is a keyboard route), the Insights charts' hidden data tables, the upload step with a real file, and a screen-reader pass.

**Speaker rename, real keyboard test: one defect, fixed.** The keyboard route exists and works: the name is a `role="button"` labelled "Double-click or press Enter to rename"; Enter opens an input labelled "Name for Speaker 1" with focus in it and the current name selected. **Defect:** after Escape (or Cancel, or a successful save) the input disappeared and focus dropped to the page body, so a keyboard user lost their place and the next Tab started again at the skip link. **Fixed** in `voices.tsx`: when editing ends because of the user, focus returns to the control that opened it (works for both the double-click and the pencil variants). Verified with real keys on the SBC meeting: Enter opens the field, Escape closes it, focus is back on the name control, and the name is unchanged. I did not save a rename (it would have written a permanent name into the owner's meeting). **Tooling note:** each `preview_start` opened a new browser tab, leaving six open pages each holding a portal session; the next meeting page then sat on "Loading the meeting…" until I closed the old tabs. That was my test setup, not a portal fault. **Still open on keyboard use:** the Insights charts' hidden data tables, the upload step with a real file, and a screen-reader pass.

**Insights charts by keyboard, and "Play from ..." that did not play (behaviour change, flagged for the owner).** **Keyboard route:** the chart marks themselves (bars, dots, columns) are mouse-only, as intended. The equivalent route is each chart's "Show as a table" disclosure: with real keys, Enter on the summary opens it, Tab lands on the table's first play button, and Enter on "Play from 6:00" moved the video to 360 s and updated the URL. All 114 interactive controls on the Insights tab have accessible names. **Defect found along the way:** the control is labelled "Play from 6:00" and the owner's original request was a "Hear the moment" action, but a seek only moved the video and left it paused. Every moment chip, transcript time, chapter chip and chart table button behaved that way. **Changed:** a person's click or key press on any of them now jumps and starts playback (the browser may still refuse; the jump has happened either way). **Deliberately not changed:** opening a link that carries `?t=` still jumps and stays paused, so a shared link never plays audio on its own. Verified with real keys on the SBC meeting: Enter on "Play from 6:00" gives paused false and the time advancing past 360; loading `?view=review&t=360000` fresh gives the time at 360 and paused true. **This is a product behaviour change, not only an accessibility fix:** if the owner prefers moments to seek without playing, revert `seek` in `workspace.tsx` to call `playerRef.current?.seek(start)` and the chapter chip to `seekTo(ms)`. **Still open on keyboard use:** the upload step with a real file, and a screen-reader pass.

**Context modal, "Paste text" tab by keyboard: one defect, fixed.** The tabs follow the ARIA pattern: only the selected tab is a Tab stop, ArrowRight selects "Paste text" and moves focus with it, the panel is labelled by its tab, and the hidden Files panel stays out of the Tab order. Tab leads to "Title (optional)", then the note text, then "Add note"; Enter adds it and a live region announces "Added ...". **Defect:** after Enter on "Add note" the form emptied, the button disabled itself while it had focus, and focus dropped to the page body, so a keyboard user had no clear place to continue. **Fixed:** focus now goes to the title field (ready for the next note). Verified with real keys; then Escape, the discard prompt, Tab to Discard and Enter closed the dialog with focus back on "Context" and no note kept. **Not tested, because it cannot be done without cost:** choosing a real file through the native file picker and starting the analysis (it would start a paid pipeline run that the budget cap now refuses). Earlier rounds verified the upload path against a stub API with real MinIO. **Still open on keyboard use:** a screen-reader pass, and the file picker by keyboard.

**Meeting-name edit on the home list, real keyboard test: the same focus defect, fixed.** Enter on a row's "Edit name for ..." control opened the name field with focus in it, but Escape (and Enter to confirm) removed the field and dropped focus to the page body, as the speaker rename had. **Fixed** in `home.tsx`: when the person ends the edit with Enter or Escape, focus returns to that row's edit control; a blur (focus already moving elsewhere) does not steal focus back. The current name is now also selected on open, matching the speaker rename. Verified with real keys on the real list: Escape returns focus to the same row's button and the field is gone; Enter on an unchanged name does the same, and the title is unchanged. No rename was saved. **Pattern worth remembering:** three inline editors (speaker, transcript line, list row) and the modal's Add-note button each lost focus when a control unmounted or disabled itself; any future inline editor needs a focus-return step and a real-key test.
- **Correction to the entry above.** I wrote "Enter on an unchanged name does the same" before checking it. My first check pressed Enter twice in quick succession and read an open input, because the second press arrived before the editor had mounted. Re-testing with the editor open confirmed it: Enter commits the unchanged name, the field closes, focus returns to the row's edit button and the title is unchanged. The claim is true now; it was unverified when written. Key-press tests need a pause between presses (or a state check) so that a render in flight is not mistaken for a result.

**Delete-meeting confirmation, real keyboard test (no defects; no code changed; nothing deleted).** Enter on the "Delete meeting" control opens a true modal (`:modal` matches). Focus starts on **"Keep"**, the non-destructive choice, so a stray second Enter cannot delete. The text says plainly what happens: "Delete this meeting from your list? The recording and its analysis are not deleted." Escape closes the dialog, focus returns to the "Delete meeting" control, and the page stays on the meeting. I never activated "Delete". **Keyboard coverage so far, all with real key presses:** skip link and focus order; the Context modal (open, trap, Escape, discard prompt, Paste text tab, Add note); the transcript line editor; the speaker rename; the meeting-name edit on the home list; the Insights charts' table route with playback; the delete confirmation. **Not covered:** the native file picker, the Assistants page's copy and export buttons, the Settings form, and a screen-reader pass.

**Assistants page by keyboard: two small gaps, fixed.** The four icon buttons per skill are named and the formatted/source pair uses `aria-pressed`. **(1) A successful copy was shown only by the button's label changing to "Copied"**, which a screen reader does not reliably announce on a focused control (a failed copy was already announced through an alert). **Fixed:** a polite live region now says "Copied <skill title>." and clears after the 1.6 s timeout. **(2) The scrollable text area was focusable with no role or name.** It is now a labelled region ("<skill title>, formatted" or "source"). Verified with real keys: Enter on "Copy skill" produced the announcement "Copied Brief this meeting.", the label went "Copied" then back to "Copy skill", and the announcement cleared. **Test-method note:** the clipboard is blocked in this browser pane, so for the success path I replaced `navigator.clipboard.writeText` with a function that resolves, for the test only; the failure path (which the pane's real clipboard block triggers) showed the existing alert "That skill could not be copied." A live screen reader may still behave differently. **Not covered:** the Settings form by keyboard, the native file picker, and a screen-reader pass.

**Settings form, read and navigated only (no values typed, nothing saved; no defects; no code changed).** The form has two fieldsets with legends ("Keys", "Models in use (set by the release)"), two password fields that are always empty on load (a saved key is never sent back to the page) with `autocomplete="off"` and a hint when a key is already saved, five read-only model fields marked `aria-readonly="true"` that stay focusable so their values can be read, and a real submit button. Every control has a label. Axe reported no violations on this page earlier. I did not press Save and did not enter any key, because that would write a credential setting. **Keyboard coverage now, all with real key presses except where noted:** skip link and focus order; Context modal; transcript line editor; speaker rename; list name edit; Insights table route; delete confirmation; Assistants buttons; Settings (structure only). **Not covered:** the native file picker, saving a Settings value by keyboard, and a screen-reader pass; all three need a person or a paid or irreversible action.

**Replicate of the lecture comparison (Haiku writers and judge, no AWS, 2026-10-09).** The first lecture pair (with the guarded wording) showed the claim check neutral to slightly negative: 2 minor faulty clauses against 0 clear. A fresh pair, with the exact production wording, resolved it. **With the claim check: 0 faulty clauses, 8 of 8 key points fully conveyed.** **Without it: 2 faulty clauses** (the third pivot framed as doubtful although the lecturer restates it as settled, and a key-figure timestamp one second early) **and 7 of 8 points.** Across the two lecture pairs the faulty-clause totals are **2 with the check against 2 without**: a wash on precise worked-calculation content, not the harm the first pair suggested. **Updated summary across all recordings, faulty clauses with the check against without it (two pairs each on the hearing and the lecture, one each on the sales call and the SBC meeting):** hearing 0 against 6 and 1 against 7; sales call 2 against 4; SBC 2 against 4; lecture 2 against 0 and 0 against 2. The check helps where a summary invents or reverses a position, and is neutral on precise calculations. **Revert criterion unchanged:** the live confirming run decides; this proxy evidence makes a revert less likely, not impossible. Still Haiku writing and judging; the production writer is a different model.

**Replicate of the SBC comparison (Haiku writers and judge, no AWS, 2026-10-09).** The SBC meeting is the recording that matters most and had one pair of writers. A fresh pair used the same rules as the first SBC pair (action-recall wording in both; the production claim-check paragraph in one). The judge wrote its own reference first (17 actions; 14 settled decisions after it corrected its own first pass of 11). **With the claim check: 0 clear faulty clauses (1 borderline: "is to be replaced" is firmer than "is going to change", but labelled tentative), action recall 13 of 17 (13 valid, 1 questionable, 0 wrong), decisions matched 13 of 14, 0 false decisions.** **Without it: 4 faulty clauses** (a reserved check, "I'll check that", shown as an agreed decision; "no login required" shown as agreed when login was still required and removal was only proposed; an action with an unclear referent not flagged as such; an outcome that contradicted its own agreed decision), **action recall 11 of 17 (10 valid, 1 questionable, 0 wrong), decisions matched 10 of 14, 2 overstated decisions.** So on the SBC meeting the check won on faults, action recall and decisions in both pairs: faulty clauses 2 against 4 and 0 against 4. Words: 916 with the check, 839 without, so it is not simply longer. **Updated summary across all recordings, faulty clauses with the check against without it:** hearing 0 against 6 and 1 against 7; sales call 2 against 4 (one pair); SBC 2 against 4 and 0 against 4; lecture 2 against 0 and 0 against 2. The check never lost clearly on faults after the over-hedging fix; it won clearly on the hearing and the SBC meeting. Same limits: Haiku writing and judging, and the production writer is a different model, so the live confirming run still decides.

**Replicate of the sales-call comparison: a wash (Haiku writers and judge, no AWS, 2026-10-09).** The sales call had one pair of writers (2 faulty clauses with the claim check against 4 without). A fresh pair did not repeat that: **with the check, 5 faulty clauses** (the Tomsoft stall conflated with the customer's current scale problem, twice; "demonstrated the workflow ... to accounting" when the accounting link was only claimed; a forecasting question marked "partly" when the feature is not built; an accounting question marked "answered" on an unverified vendor claim) plus a timestamp slip; **without it, 3 content faults and 2 timestamp slips** (the same stall/scale conflation and the same accounting overstatement, and a question marked "partly" that the customer answered "yes"). **Key points fully conveyed: 4 of 8 with the check, 3 of 8 without (one missing: that the forecasting feature is not live).** Both lists missed the same real follow-ups (a hardware supply offer, confirming the accounting connection, a recording follow-through), and the judge excluded the promised mobile scanner demo as demo content, so both versions omitting it is not counted against either. **Across the two sales pairs the faulty-clause totals are 7 with the check and 7 without: a wash.** **Corrected overall picture, faulty clauses with the check against without:** hearing 0 against 6 and 1 against 7 (clear win); SBC meeting 2 against 4 and 0 against 4, with higher action recall and decision match in the second pair (clear win); lecture 2 against 0 and 0 against 2 (wash); sales call 2 against 4 and 5 against 3 (wash). **Honest reading:** the claim check clearly helps where a summary can reverse a position or promote a reservation to a decision (hearings, working meetings), and does little on a vendor demo, where the typical fault is believing a vendor's claim, which a clause-by-clause check against the transcript does not catch. It has not been shown to hurt on any recording once the over-hedging fix was in. The live confirming run still decides. A candidate for the next prompt change, untested: treat a vendor's "we can connect to X" as a claim, not a demonstration or an answered question.

**Eighth proxy experiment: a "vendor claims" rule (not adopted; one pair; Haiku writers and judge, no AWS, 2026-10-09).** The most common fault on the sales call is believing a vendor ("we can connect to that" shown as "demonstrated"; a claimed integration marked "answered"). I tested an added paragraph on top of the production claim check: a vendor's statement that its product can do something is a claim, written as what the vendor said and never as shown unless it is shown on screen; a capability still being built is not live; a question answered only by a capability assertion is "partly" answered. The comparison was against the check-only output of the sales replicate. A blind judge wrote its own reference first. **With the vendor rule (607 words): 2 faulty clauses** (a misreported introduction; a question marked "open" that is "partly"), **key points fully conveyed 2 of 8 (5 partial, 1 missing: that the forecasting feature is not live), 2 of 2 actions valid, the promised mobile scanner demo missed. Check only (572 words): 5 faulty clauses** (the stall blurred with the current scale problem, twice; two unshown integrations stated as demonstrated; an accounting question marked "answered" on a claim), **6 of 8 points fully conveyed, 2 partial, 0 missing, 3 of 3 actions valid.** **Reading:** the rule did what it was meant to (no claim shown as demonstrated), but this writer also became vaguer: the forecast caveat and the mobile-demo follow-up disappeared and full coverage fell from 6 to 2. Completeness is the weakest score, so trading coverage for fewer faults is the wrong direction, as with the anti-padding rule. One pair cannot separate the rule's effect from writer-to-writer variance. **Decision: not adopted; prompts unchanged.** **If revisited:** replicate with fresh writers first; if the coverage loss repeats, try a narrower wording that only reclassifies "answered" for capability assertions and leaves the summary and chapters alone. **Judge note:** the judge was told to treat timestamp slips of a few seconds as non-faults, unlike the earlier sales judging, so the fault counts here are not comparable with the earlier sales pairs.

**Replicate of the "vendor claims" comparison (Haiku writers and judge, no AWS, 2026-10-09): the first pair's coverage loss was writer variance; the rule's consistent cost is actions.** A fresh pair of writers, same wording, judged blind (the check-only version was Output 1). **Check only: 2 faulty clauses** (a summary saying "no decision, date or commitment is recorded" against its own listed commitment, and a question marked "answered" that is "partly"), **4 of 8 points fully conveyed, 4 partial, 0 missing; 4 of 4 actions valid** (including Lee's promised mobile scanner demo); missed 3 real follow-ups. **With the vendor rule: 2 faulty clauses** (an outcome sentence with no qualifier for the transcript gap, and a department question marked "open" that the customer's own list answered), **5 full, 3 partial, 0 missing; 2 of 2 actions valid, missing 4** (the mobile scanner demo among them, although the same output's summary mentions it). **Across both pairs, averages (check only against with the vendor rule): faulty clauses 3.5 against 2, fully conveyed points 5 against 3.5, valid actions listed 3.5 against 2.** The rule reduces faults a little on average, the earlier large coverage loss did not repeat (it was one writer), but **both vendor-rule writers dropped the promised mobile scanner demo from the actions**: classifying a vendor's offer as a claim pushes a promised follow-up out of the action list, and actions are the dimension already scoring 2 to 3. **Decision: still not adopted; prompts unchanged.** The narrower variant noted earlier (reclassify only "answered" questions for capability assertions, leave summary, chapters and actions alone) has not been tested and is the only form worth trying. Same limits: Haiku writing and judging; a live run decides.

**The narrow "vendor claims" variant (rejected; one pair; Haiku writers and judge, no AWS, 2026-10-09).** After the full vendor rule cost actions in both pairs, I tested a variant that only changed question statuses (a question answered only by a vendor asserting a capability is "partly" answered; the rule applies to the status only), against the check-only output of the last replicate. **Narrow rule: 4 faulty clauses plus a timestamp slip** (the summary still said Lee "demonstrated ... the AI agents and forecasting" and the accounting link, which were claims; an outcome line contradicted a quoted commitment; a chapter tied "stuck on scale" to the wrong question), **7 of 8 points fully conveyed, 4 of 4 actions valid** (including the promised mobile scanner demo, which the full rule dropped). **Check only: 2 faulty clauses** (both about the four-departments list being confirmed when Ravi had only asked), **7 of 8 points, 4 of 4 actions valid.** **Reading:** the narrow rule kept the actions (the full rule's cost) but fixed nothing, because the claimed-as-shown faults sit in the summary and chapters and not in the question statuses. So the only wording that would address them is one that touches the summary, which is the full rule and its action cost. **Decision: the "vendor claims" line of work is closed; no variant is adopted.** The sales call's characteristic fault (believing the vendor) is left to the live run and to the claim check as it stands. Same limits: one pair, Haiku writing and judging.

## Adversarial check of the read-time filters (2026-10-09, no model calls)
Fed the `gate.py` commentary filter and the first-person promise pattern ordinary English a lecture or a negotiation would contain.
- **Found:** the commentary filter removed whole sentences that were content, not transcript mechanics ("the line labelled Q3 in the chart, which rose 12%", "in the following turn of the protocol handshake", "the continuing argument over funding"), so a lecture about charts or code would lose real items. The promise pattern read refusals as promises ("I can't make Friday", "We will not do that") and so could bind an action to its speaker, and it missed "I'm gonna" and "We're going to".
- **Fixed:** positional wording (continuing argument, in the next line, from the previous segment) now counts as commentary only when the same clause also names a speaker; the unambiguous marks (span ids, "line labelled Speaker 3") still go. The promise pattern in `gate.py` and `worker/graph/digest.py` excludes "n't", "not" and "never" after the verb and accepts the "'m/'re gonna/going to" contractions and curly apostrophes.
- **Pinned by:** `test_positional_wording_is_removed_only_when_it_is_about_the_transcript_and_a_refusal_is_not_a_promise` (API) and `test_a_refusal_is_not_a_first_person_promise_and_a_contraction_is` (worker).
- **Not measured on a live run.** The effect on the Round 13 numbers is expected to be small; it removes false drops and false owners rather than adding content.
- **Second finding, same check (due phrases):** the time-word test that decides whether a due phrase is shown (`_due` in the worker, `dueText` in the portal) rejected real deadlines: "next sprint", "by noon", "ASAP", "in a fortnight", "by midnight", "immediately". It still rejects names and conditions ("Lee", "once approved", "after the demo"). Added sprint, noon, midnight, midday, overnight, fortnight, ASAP, immediately and "right away" in both places, and the refusal-safe promise pattern in the portal copy too (it had the same "I can't" bug). Pinned by the worker test `test_a_due_phrase_needs_a_time_word_but_not_only_a_weekday_or_number` and the web `digest.test.ts` assertions.
- **Third finding, same check (malformed model output):** a seeded fuzz (5 seeds x 4,000 cases per function, 12% of fields replaced by numbers, booleans, NaN, nested lists, unhashable objects, or deleted) over the worker's `ground_digest` and the API's read-time `_digest`.
  - **Worker:** crashed when `positions` (a disagreement's sides) was a number, boolean or string, which would have lost the whole digest for that meeting. `_clean_item` now turns any non-list `positions` into an empty list.
  - **API:** the read-time check crashed on damaged stored rows (non-list `span_ids`, an unhashable or list-valued `assignee`, a list-valued `answer_span_id`), which would have stopped the meeting opening. It now reads such fields as empty and drops only the damaged row. The worker writes well-formed digests, so this needs a damaged or hand-edited ledger, but the cost of a crash there is the whole meeting.
  - **After the fixes:** 0 crashes on both over the same seeds. Pinned by `test_a_model_that_sends_positions_as_a_number_or_text_cannot_lose_the_digest` (worker) and `test_a_damaged_stored_digest_loses_the_damaged_rows_and_never_the_meeting` (API). The fuzz harness itself is a scratch script, not in the repo.
- **Same fuzz on the portal:** `parseDigest` and the helpers that read it (`hasOutcomes`, `chapterAt`, `dueText`, `promisedByOwner`, JSON round trip) over 5 seeds x 4,000 mutated digests: 0 crashes. The parser was already defensive; no change.
- **Fuzz of the MCP surface through the real HTTP app (no model):** 3,000 requests against a seeded ready meeting: every tool with 15% of its arguments replaced by junk (null, numbers, booleans, 5,000-character strings, path traversal, NUL, emoji, nested lists, huge integers), an unknown or non-string tool name, and random methods (tools, resources, prompts, tasks, ping) with junk params. Outcomes: 293 ok, 70 tool errors, 2,024 protocol errors, 613 event-stream bodies. **0 responses that were not 200/202, 0 containing a traceback, a file path or an exception name.** No change needed. Scratch harness, not committed.

## Hostile context files and hidden text (2026-10-09, no model calls)
- **Converter:** fed ten hostile files through the real converter (random bytes named `.pdf`, an empty `.docx`, a fake `.xlsx`, a NUL-laden `.md`, a 50 MB single line, a 100,000-column CSV, a 200 MB-uncompressed zip-bomb `.docx`, a 200-character file name, a BOM CSV, a right-to-left-override text). Every one either converted or failed with a plain sentence in under a second; peak child memory 161 MB. No change needed there. **Still open:** a hard memory limit (`RLIMIT_AS`) cannot be checked on macOS, which does not enforce it, so it was not added blind; do it on the Linux host with a measured ceiling.
- **Found:** nothing removed invisible text. The Unicode Tags block (U+E0000 to U+E007F) is invisible in most viewers and is a known way to hide instructions in a document a model reads; bidirectional overrides and isolates reorder what a person sees. Both passed through to the model, and to the portal in a file name.
- **Fixed:** `context/convert.py clean` (the single exit for plain, CSV, JSON and converted text) removes the Tags block and U+202A to U+202E and U+2066 to U+2069. Joiners and the left/right marks stay (Persian, Indic, Arabic and emoji need them). The loader also cleans a cached conversion on the way out, so entries cached before this change are covered. The API strips the same characters and control characters from a context file name and refuses a name that is only such characters.
- **Pinned by:** `test_text_a_person_cannot_see_but_a_model_reads_is_removed_and_real_scripts_are_kept`, `test_a_conversion_cached_before_the_cleaning_rule_is_cleaned_when_it_is_read_back` (worker) and `test_a_context_file_name_loses_hidden_and_direction_override_characters` (API).
- **Not done:** the same characters can arrive in a meeting's own spoken transcript only through the speech model, so no strip was added there; a person's typed purpose and notes are their own text.
- **Oversized payloads through the real HTTP app:** a 1,000,000-byte request cap (`server.py _MAX_BODY`) answers 413 before buffering (a 60 MB body took 0.07 s, an 8 MB and a 30 MB edit under 0.05 s); a span edit of 100 KB to 900 KB inside the cap gets "text is too long"; every oversized field (speaker name, title, purpose, edit text) was refused. No change needed.
- **Full suites on the committed tree after these rounds (2026-10-09):** worker 238, API 63, contracts 11, Jev 22, web 72, typecheck clean.

## Independent review of the hardening commits (2026-10-09)
A reviewer with no access to my conclusions read the code diff of the four fixes above and reported seven findings; each was reproduced by running it before any change. All seven were real.
- **Fixed:** (1) "span ID" in running prose (a tracing or HTML meeting) dropped the whole row; only the field name `span_ids` and an id list written out ("span id: s4") count now, and sentences are judged one at a time so one positional sentence no longer takes its neighbour with it. (2) Stripping the Tags block broke the England, Scotland and Wales flags; those three exact sequences are kept, and the same wrapper around any other text (a fake flag carrying hidden words) is still stripped, which a test pins. (3) Plural time words were rejected ("in two weeks", "two months", "several quarters", "by Fri"): plurals and weekday abbreviations (not sat/sun, which are ordinary words) are accepted. (5) The portal's digit test was ASCII-only while the worker's was Unicode, so "３日" and "٣ أيام" were stored then hidden; the portal now uses `\p{Nd}`. (6) Variation selectors beyond the first block, the word joiner, the byte-order mark and C1 controls survived; they are stripped in documents and file names (the zero-width space, joiners and direction marks stay: Thai, Persian, Indic, Arabic and emoji need them). (7) Positional commentary was only caught when the clause said "Speaker N"; the clause now also counts when it names a speaker the digest lists, so "In the following line, Priya completes the thought" goes while "in the next line of the loop" stays. Also the error for an all-invisible file name no longer talks about 200 characters.
- **Fixed in part (4):** "We will not only fix it but test it" is now a promise ("not only" is exempt from the refusal rule).
- **Left on purpose:** "I can see the issue" and "we're going to the offsite" still read as promises (the pattern has no verb check; its only effect is binding a sole speaker as owner when the stored owner never spoke the cited line, and a false bind needs that exact combination); "I will definitely not" still reads as a promise; non-English due words ("mañana", "nächste Woche") are not recognised, so a non-English meeting loses its due dates (the product is English-first; revisit if that changes).
- **Pinned by:** `test_span_id_in_running_prose_stays_and_named_speakers_count_as_commentary` (API), the extended due, promise and context tests (worker), the file-name test (API) and `digest.test.ts` (web).
- **Method note:** an independent read found seven real defects in four small commits that my own tests had all passed. The first-pass tests only tried the inputs I had thought of when writing the rule.

## Second independent review: the grounding core (2026-10-09)
A fresh reviewer, told the intent but given no conclusions, read `graph/digest.py`, `graph/numbers.py` and the API's `_digest` and returned eight findings, each reproduced by a run. Seven reproduced as stated and I verified them again myself before changing anything; each fix was checked against all 227 stored digest items with `scripts/audit_digests.py`, which caught one regression of mine (below).
- **Fixed, the one that mattered most:** `numbers.scan` ignored magnitude words, so `$5 million` grounded against "$5 billion", `1.5 billion` against "1.5 million users" and `$50k` against "$50", and "a million dollars" or "half" grounded against a line with no figure at all (the check was vacuous when nothing lexed). This is the shared claim-evidence scan, not only the digest. Digits and spoken numbers now scale by thousand, million, billion, trillion, hundred and "k" the same way; a hyphen between two digits is a range, not a minus; a key figure must lex as at least one quantity. `1,500,000` now matches "1.5 million". **My first version scaled digits but not "fifty k" and the audit showed 23 of 25 stored figures failing ("50k" against "fifty k", a real fact); fixed on the word path, back to 25 of 25.**
- **Fixed:** chapters (two on one start line gave a zero-length duplicate; an end line before the start gave a zero-length last topic; a stored overlap is now clipped to the next start); identical items collapse (summary, decisions, actions, figures, questions, risks, concepts, perspectives, disputes); read time: a chapter whose gist was only commentary keeps its title instead of vanishing, an answer that was only commentary leaves the question unanswered, a dispute with one side left is dropped, risk and concept text is cleaned (the field is `risk`, `_PROSE_KEYS` lacked it); two actions sharing only function words ("that", "with") are no longer linked; outside an ordinary meeting an action whose owner did not speak the line is dropped instead of kept ownerless; a weekday or month in a due phrase must have been said in the cited lines or two either side, else no due date shows.
- **Left on purpose, with the data:** (a) a decision's claim need not be anchored in the lines it cites. Measured on stored digests: decisions 7 of 7, actions 10 of 10, concepts 26 of 26 and risks 21 of 22 cite a claim anchored in their own lines, so a strict rule fixes a case that does not occur and would drop 1 of 22 correct risks; revisit if live runs show mis-anchored "confirmed" labels. (b) A key figure's `what` text is never grounded ("Revenue grew 15%" survives against "fell 15 percent"); it needs meaning, not lexing. (c) Several-speaker owner binding accepts any voice that spoke any cited line, and an unlabelled line cannot check a speaker label (no diarization means no labels to check). (d) A speaker name is not checked against self-introduction. (e) A row with one unknown cited id is dropped whole at read time but kept in part by the worker; the strict side is intentional ("never show an item without evidence on this graph") and a span only disappears when a person removes it. (f) Spoken forms "third of November" and "two point five percent" are not read as numbers; they fail safe (the figure is dropped, not wrong).
- **Pinned by:** `test_a_magnitude_word_is_part_of_the_number_it_follows`, `test_a_key_figure_with_no_number_in_it_cannot_ground_against_any_line`, `test_repeated_items_collapse_and_two_topics_cannot_start_on_one_line_or_have_no_length`, `test_two_actions_that_share_only_function_words_are_not_linked`, `test_outside_an_ordinary_meeting_an_action_whose_owner_did_not_speak_the_line_is_dropped`, `test_a_weekday_in_a_due_phrase_must_have_been_said_near_the_lines_it_came_from` (worker) and `test_read_time_cleaning_keeps_what_is_left_and_never_leaves_an_empty_answer_or_one_sided_dispute` (API).
- **Not measured on a live run.** The number scale change also affects claim grounding in new analyses (stricter in one direction, looser for "1,500,000" against "1.5 million"); the first live run after the cap lifts should be checked for any change in the share of claims demoted to unresolved.

## Authorization, ledger and concurrency check (2026-10-09, run directly, no model calls)
- **Subject isolation, passed:** with two authenticated subjects on the real HTTP app, subject B against subject A's ready meeting got the same "not found" as for a meeting that does not exist on every operation (get_meeting, read_graph, read_span, accept_action, revise_text, merge_speakers, cancel_meeting, subscribe, and resources graph, brief, review, media, captions and brief exports), so existence is not confirmed either; resources/list and tasks/list do not leak; tasks/get, tasks/result and tasks/cancel on A's task id return the same text as an unknown id. A's token with B's session (or the reverse) gets 403 and no token gets 401. After B's edit, speaker, merge and cancel attempts A's text, speakers and status were unchanged. The same matrix on the real ledger `Port` (not only the in-memory double): wrong-subject calls on every method raise not_found or return None, nothing is stored (an export attempt did not land), and the file is mode 0600.
- **Concurrency, passed:** 8 threads, 1,200 edits across two meetings, no errors; the atomic save (one lock, temp file, fsync, rename) reloads to exactly what memory held. The per-subject limit of 8 tasks is counted per subject, not per session, so more sessions do not bypass it; a task's lifetime is clamped to 24 hours.
- **Found and fixed:** (1) a ledger file that was valid JSON but not an object (for example a bare list of rows, or `null`) was read as "no meetings" and then rewritten as empty on the next save, silently erasing every meeting in it; any damaged or differently shaped file is now refused at start, left byte for byte as found, and the error names the file and the way out. (2) Text edits were appended to `revisions` forever and the whole file is rewritten on every save, so repeated edits grew the ledger without bound (a 300-edit test now stays under 3 KB); only the newest correction per span is kept (it is the only one re-analysis replays) and the list is capped at 5,000, with speaker renames untouched. (3) The three writers of `revisions` assumed the key exists; a hand-edited or imported row without it crashed an edit; they now create it, like the reader already did.
- **Pinned by:** `test_a_ledger_that_is_damaged_or_the_wrong_shape_is_refused_and_left_exactly_as_found` and `test_repeated_text_edits_keep_one_revision_per_span_and_the_ledger_stays_small`.
- **Still open (unchanged):** the ledger is one JSON file rewritten whole on every save (progress messages included); fine at this size, not at many users, and the move to a database is the real fix. The sub-agent version of this review was declined by the owner mid-session, so it was done inline; no independent second reader saw this area.
- **Fuzz of the portal's graph layer (2026-10-09):** `parseGraph`, `mergeGraph` and the chart data functions (`voiceStats`, `buckets`, `handoffs`, `topicMix`, `distinctClaims`, `evidenceMix`, `claimKinds`) over 5 seeds x 300 mutations of the largest real projected meeting (2,157 spans), 1,500 runs. Two crashes, both in `buckets`: one corrupt span end (a huge number) asked for an enormous array, and a negative span start indexed before the first bucket; either would blank the Insights tab. The bucket count is now capped at 1,000, a non-finite duration yields no chart, the start index is clipped, and the portal's duration ignores non-finite ends. After the fix, 0 crashes over the same seeds. Pinned by a test in `analytics.test.ts`. The components themselves were not fuzzed (only their data), and the fuzz harness is not in the repo.
- **Hostile text through every export (2026-10-09, no model calls):** the same string (`<img src=x onerror=...>"><script>...`) in the title, speaker name, summary, outcome, chapter, decision, action, question, dispute, perspective, figure, risk, concept and diagram of a digest, a mermaid diagram carrying `click ... call` and `javascript:` directives, spreadsheet formulas in an action's text, owner and due, and caption text containing `-->`, tags, a `<v>` voice tag and a blank line followed by `NOTE`. Results: the HTML has no script tag, no `on*=` attribute and no `javascript:`; the CSV prefixes an apostrophe to a leading `=`, `+` or `@`; the xlsx has no formula cells; captions escape angle brackets and collapse the blank-line injection; the PDF writer produced framed output for emoji, CJK, right-to-left, NUL and escape characters, a 5,000-character unbroken token, unbalanced parentheses and backslashes with PDF keywords, a 200 KB paragraph (54 pages) and 3,000 repeated items (188 pages) in about 10 ms. No change needed. **Not checked:** PDF structure beyond the `%PDF` header and `%%EOF` trailer (no qpdf or pdfinfo on this machine), and how a real PDF reader lays out the long unbroken token.
- **Measured effect of the number-scan change on real claims (no model calls, 2026-10-09):** the old scan (commit 3dd19d1) and the current one were run on every stored claim that cites a line: 2,120 claims across 11 meetings (314 contain a number; 392 more cite no stored line and were skipped). **0 of 2,120 changed result, in either direction.** The magnitude words and the range dash do not occur in a way that moves any real claim, so the earlier note to check the claim-demotion rate on the first live run is downgraded to a routine glance. Caveat: the stored `text` is the claim's wording and may differ slightly from the proposition the worker checks, and only the first cited line was compared.
- **Measured effect of this session's read-time changes on real meetings (no model calls, 2026-10-09):** each of the 8 stored digests was projected through the API as it was at commit 3dd19d1 and as it is now (commentary filter, promise rule, damaged-row handling, chapter clipping, unleaked answers, one-sided disputes, risk and concept cleaning) and the results diffed: **0 differing items.** The changes are edge-case defences; on the meetings analysed so far they neither drop nor alter anything, so they carry no regression risk for existing meetings. The worker-side changes (figures, dedupe, link, owner and due rules) only apply to new analyses and are measured by the live run.

## Dependency advisories and the diagram surface (2026-10-09)
- **`npm audit --omit=dev` (portal): 10 advisories (1 low, 7 moderate, 2 high), none new code of ours.** `mermaid` 11.12.2 is below 11.16.1 (several moderate: infinite-loop denial of service in gantt, xychart and radar diagrams, CSS injection into sibling page elements and through `classDef`/configuration, prototype pollution in configuration and architecture diagrams); `lodash-es` (high: code injection in `_.template`, prototype pollution in `_.unset`/`_.omit`) and `chevrotain`/`langium` come in through mermaid; `postcss` (high: XSS in stringified CSS, source-map file reads) comes in through `next` 15.5.27 and is fixed only in `next` 16.4 (a major upgrade); `katex` (low) through mermaid. **No upgrade was made: it downloads packages and the Next fix is a major version, which is the owner's call.** The recommended next step is `npm audit fix` (the mermaid and lodash fixes are non-breaking per the audit) plus the full web suite and a visual check of the diagram, then a separate decision on Next 16.
- **Exploitability here:** `postcss` and `next` advisories concern attacker-controlled CSS or source maps at build time; the portal feeds neither. The mermaid advisories are reachable because the portal renders diagram text the model writes from a recording, which a speaker can influence. The portal already renders with `securityLevel: "strict"`, `htmlLabels: false`, and strips script, foreignObject and event attributes from the SVG, and the worker already removes `%%{init}` directives, styling, links, `javascript:` and tags from the source.
- **Found:** the digest diagram contract is a flowchart or a sequence diagram, but the worker accepted every mermaid type in its shared header list (gantt, xychart, radar, architecture, state diagrams with `classDef`, class, pie, mindmap and more), so a recording could steer the model into exactly the diagram types that carry the published denial-of-service and CSS-injection flaws; the API and portal passed them through.
- **Fixed (works with or without the upgrade):** only `flowchart`, `graph` and `sequenceDiagram` are kept, at three layers: the worker when grounding, the API at read time for already-stored digests, and the portal's digest parser. A source whose first word is anything else (including a leading comment) is refused. All 6 stored real diagrams are flowcharts, so nothing existing is hidden. The older brief path that renders markdown with mermaid fences is a separate code path upstream, but both paths end in the portal's one `Diagram` component, which now hands the renderer only those three types (`lib/diagram.ts isDrawable`); any other source is shown as plain text, the component's existing fallback. Checked in the live portal: a stored flowchart still draws (one figure, one SVG, no fallback).
- **Pinned by:** `test_only_a_flowchart_or_sequence_diagram_survives_whatever_else_the_model_draws` (worker), `test_a_stored_digest_diagram_of_any_other_type_is_not_shown` (API) and `only a flowchart or a sequence diagram is kept` (web).
- **Secret scan (2026-10-09, offline):** tracked files and the whole branch history searched for AWS access key ids, Hugging Face, OpenAI-style, GitHub and Slack tokens, private-key blocks and bearer strings. Matches were code only (the API's own list of secret markers it redacts, and a keyword argument name in `media/storage.py`); the history search was empty. The local `.env` (real keys) and `.local/` (ledger with transcripts) are git-ignored and untracked; `.env.example` holds only `replace-me` placeholders and model names; no default credentials appear in scripts or code. Nothing to change.

## Where the walkaway is thin: a no-model coverage diagnostic (2026-10-09)
`scripts/audit_coverage.py` (new, reproducible) reads the 8 stored meetings through the API gate and measures coverage without a model. Chapters cover 100% of every recording (the contiguity rule makes that structural, so it says nothing about quality). The informative columns:

| recording | minutes | chapters | spoken lines cited | longest stretch with no cited line | items per 10 min |
|---|---|---|---|---|---|
| 20 to 25 minute recordings (6 of them) | 20 to 25 | 6 to 8 | 16% to 46% | 1.2 to 3.3 min | 9.0 to 13.5 |
| 55-minute SBC meetings (2 of them) | 55 | 7 to 8 | 13% and 17% | 3.7 and 3.3 min | 6.0 and 8.2 |

- **Finding:** detail density falls as the recording gets longer. The 55-minute meetings have the fewest items per ten minutes, the lowest share of lines cited and the longest uncited stretches, and Round 13 scored the SBC meeting 3 for completeness.
- **A likely cause in the prompt (not changed):** `contracts/prompts/meeting.digest.v1.yaml` fixes the summary at "three to five sentences" for any length and allows "three to ten chapters, more for longer recordings"; the action pass and the other lists have no length scaling at all. Five sentences cover a 20-minute call and thin out a 55-minute one.
- **Hypothesis for the confirming run, not a change:** scale the summary and the chapter count with the recording's length (for example up to about eight sentences past 40 minutes) and re-measure completeness and noise. Do not ship it unmeasured: the ledger already holds five prompt additions that looked sensible and made results worse (coverage pass, signal-only, vendor claims, stricter decisions, anti-padding). The test is the same blind scoring plus this script; keep it only if completeness rises without more faulty clauses.
- **Limit of the diagnostic:** lines cited is not the same as content covered (a summary sentence can cite one line and cover a minute of discussion), and 8 meetings is a small sample; it shows where to look, not what to change.
- **Summary length against recording length (stored meetings, same date):** the summary is 4 to 5 sentences and 83 to 127 words on every recording, so words per recorded minute are 4.2 to 6.4 on the six 20 to 25 minute recordings and **1.9 and 2.0 on the two 55-minute ones**, about a third of the coverage per minute. The 55-minute meetings do carry more actions (7 and 14) and 3 decisions each, so structured items scale somewhat with length; the prose summary does not. This supports the hypothesis above and narrows it: scale the summary (and check the chapter count) with length, leave the structured lists alone.

**Ninth proxy experiment: scale the summary with recording length (rejected; Haiku writers and blind judges, no AWS, 2026-10-09; the owner approved sub-agents for this test).** The coverage diagnostic above suggested the fixed three-to-five-sentence summary thins out on long recordings. I tested the obvious cure on the two recordings scored in Round 13: the same writer rules (summary, outcome, calibration and claim check, copied from the production prompt) with the summary line either unchanged (A) or "three to five sentences for a recording of up to twenty minutes; for a longer recording add about one sentence for every further ten minutes, up to ten sentences" (B). Two Haiku writers per condition on the 55-minute SBC meeting, one per condition on the 20-minute sales call as a control, each told the recording length. Outputs were shuffled under neutral labels; one blind Haiku judge per recording wrote its own 12 (SBC) or 8 (sales) must-know points from the transcript first, then scored each output and counted faulty clauses against the transcript.

| recording | condition | words | sentences | fully conveyed | partial | missing | faulty clauses | padding |
|---|---|---|---|---|---|---|---|---|
| SBC, 12 points | A1 current | 387 | 5 | 8 | 4 | 0 | 1 | 2 |
| | A2 current | 304 | 5 | 7 | 5 | 0 | 1 | 2 |
| | B1 length-scaled | 546 | 8 | 6 | 4 | 2 | 1 | 5 |
| | B2 length-scaled | 436 | 8 | 6 | 5 | 1 | 1 | 4 |
| sales, 8 points (control) | A current | 257 | 5 | 3 | 5 | 0 | 1 | 3 |
| | B length-scaled | 323 | 5 | 6 | 1 | 1 | 2 | 4 |

- **Result: not supported.** On the long meeting the longer summaries conveyed no more (6 and 6 of 12 fully against 8 and 7), missed more (3 missing against 0), and carried more padding (9 against 4); faulty clauses were level at 1 per output. The writers did follow the rule (8 sentences against 5).
- **Noise floor, from the control:** on the 20-minute call both writers wrote 5 sentences (the rule does not change anything under 20 minutes) and still differed by 3 fully-conveyed points and 1 faulty clause. So gaps of about 3 points are what one writer per condition produces by chance; the SBC gap is of that size, so the honest reading is "no evidence of a gain, and the direction is against it", not "proven worse".
- **Decision: not adopted; the prompts are unchanged.** It joins the earlier rejected "say more" additions (coverage pass, anti-padding, vendor claims): more words buy more padding, not more of the points a reader needs. The thin coverage on long recordings (summary words per recorded minute roughly a third at 55 minutes) is real, but the summary's length is not the lever.
- **What this points at instead (untested):** completeness lives in the structured lists, not the prose. The 55-minute meetings already carry more actions and decisions; the points the judge listed that no summary conveyed were mostly specific commitments, rules and conditions ("only outreached companies go into the CRM", "output does not persist until saved", the meeting-day order of next steps). A dedicated field for rules, conditions and dependencies would carry those; that is a schema change and has not been built or tested. Same limits as before: Haiku writes and judges, two writers on the SBC meeting, one on the control, one judge per recording.

**Tenth proxy experiment: a separate "rules, conditions and dependencies" list (rejected; Haiku writers and a blind judge, no AWS, 2026-10-10).** The ninth experiment suggested that what no summary conveyed were specific rules and conditions, so I tested the obvious structural fix on the 55-minute SBC meeting: the same writer rules plus a `conditions` field ("the rules, conditions, constraints and dependencies the speakers state, one line each ... only what a line states, with the speaker's own certainty; at most twelve lines"). Two Haiku writers on the new wording (C) were scored together with the two existing current-wording outputs (A1, A2) by one fresh blind judge, shuffled, against the **same fixed 12 key points** the ninth experiment's judge wrote, so the numbers compare directly.

| writer | words | fully conveyed | partial | missing | faulty clauses | padding |
|---|---|---|---|---|---|---|
| A1 current | 387 | 9 | 3 | 0 | 0 | 3 |
| A2 current | 304 | 7 | 5 | 0 | 0 | 2 |
| C1 with conditions list (9 lines) | 470 | 8 | 2 | 2 | 1 | 3 |
| C2 with conditions list (12 lines) | 565 | 8 | 3 | 1 | 0 | 5 |

- **Result: not supported.** The conditions list conveyed no more than the current wording (8 and 8 fully against 9 and 7), missed more (3 against 0), and cost one faulty clause and more padding. The same A outputs scored 8 and 7 under the ninth experiment's judge and 9 and 7 here, so the judge is consistent to about one point; the writer-to-writer spread (about 3 points) is the larger noise.
- **Decision: not adopted, nothing built; the schema and prompts are unchanged.** That closes both ideas this diagnostic suggested (longer summary, separate conditions list). The proxy evidence now says that, with Haiku as the writer, adding output (words, sections, passes) does not raise the share of key points conveyed on the long meeting; it raises padding and sometimes faults.
- **What is left, and cannot be tested offline:** (1) the production writer is a different, stronger model, so none of the proxy results transfer with confidence in either direction; (2) the live confirming run, scored the same way as Rounds 12 and 13, is the only measurement that counts; (3) if completeness stays at 3 there, the remaining candidates are model choice or splitting the writer into per-chapter passes (each pass reads one stretch with the whole meeting as context), which is a pipeline change and is not built.
- **Limits:** Haiku writes and judges, two writers per condition, one recording, and the judge can see that some outputs have a conditions section, so it is not blind to the format.

## Visual identity and on-screen reading: live runs on the FoodFlow and SBC slices (2026-10-10)

**Question.** Speaker names were missing or wrong, and the visual side of the analysis was shallow. Round 16 (live, first model calls after the budget cap was lifted) used the Pegasus video model for on-screen text and names; Round 17 replaced that with a frame reader and an identity resolver. Both ran on 10-minute slices (FoodFlow minutes 10 to 20; SBC minutes 40 to 50), with the cached transcript and voices, so the only differences are the visual stages and what they feed.

**Round 16 finding (Pegasus reads the screen): rejected.** On the two real recordings Pegasus invented content. On the SBC HubSpot screen it returned a table of "John Doe / Jane Smith / Bob Johnson" with example.com emails (the frames show a HubSpot Scouting list of real contacts); on FoodFlow it reported people named "Raj" and "Presenter" and missed the dashboard figures ($184,750, $96,320, $312,480). It also stamped most screens at the start of their 3-minute window. Worse, those names flowed on: the main FoodFlow speaker (53% of talk) was named "Raj" at confidence 1.0 ("visual+audio"), and the SBC main speaker "John Doe". Pegasus is now used only for a no-invention description of what happens on screen; nothing identity-related is taken from it.

**Round 17 design.**
- `visual/frames.py`: one frame about every 8 s (at most 160 frames; frame-accurate ffmpeg seek; 1280 px) is read alone by Sol (`meeting.frame.v1`, schema-constrained) under a "copy only what is legible, mark the rest [unreadable]" rule. A probe on one real frame read the FoodFlow dashboard exactly and named the outlined speaker. Frames of one screen are merged (cleaned word sets, URLs and unreadable fragments ignored, title must agree); the cleanest reading wins. Raw readings are cached, so a merge-rule change does not re-pay the model.
- `identity/resolve.py`: names are matched to the diarizer's voices by time. A mark counts only if it discriminates: the share of a voice's talk carrying the mark minus the mark's rate while that voice is silent ("lift"). A person pinned to the stage is marked about 70% of the time whoever talks, and the first version let that name four voices (it merged a different speaker into the presenter). Competing voices are decided by lift, then by who talks at least three times more; otherwise nobody gets the name. Auto-merge needs two voices that each follow the mark strongly and never talk over each other. Notetaker bots, truncated labels, devices and placeholder names are dropped.
- Teams specifics found in the real frames: the floating bottom-left label during a screen share names the person sharing, not the person speaking; only the outlined thumbnail marks the speaker.
- Names and the screens go to the digest writer (`known_names`, `on_screen`, both prompts identical), and the portal shows an "On screen" section.

**Results (blind Haiku evaluators, old against new in random order, 4 real frames as ground truth for the screen lists).**

| | FoodFlow old | FoodFlow new | SBC old | SBC new |
|---|---|---|---|---|
| attribution | 1 | 5 | 1 | 5 |
| actions | 2 | 4 | 3 | 2 (thin, owner correct) |
| faithfulness | 3 | 4 | 3 | 4 |
| key points of 8 | 7.5 | 7.5 | 6 | 6 |
| screens consistent / contradicting the frames | 0 / 1 | 4 / 0 | 0 / 2 | 4 / 0 |
| screens accuracy and detail | 1 | 4 | 1 | 5 |

- Voices named from the picture: FoodFlow Ly Ho and Ravi Goyat; SBC Maddy and Jason Pham (talk shares 47% and 53% in the slice, matching the portal screenshot that prompted this work). The four FoodFlow voices nothing could name (including the presenter's other id and a voice that says "pass the floor to Lee") stay unnamed on purpose and carry the red marker; registering one of them as Ly Ho through the dialog merged it into his voice (53% + 2.5%), raised the stale banner, and a live Reindex started.
- Screen entries: 30 became 10 (FoodFlow) and 21 became 8 (SBC) after the merge fix, replayed on freshly read frames.
- **Not improved:** completeness is level (the same 6 to 7.5 of 8 points); Maddy's own commitments (staging test, sending the URL) are still not listed as actions; a question that was answered is still sometimes shown unanswered (both versions, an older defect); the digest can repeat on-screen wording that the frames cannot confirm ("View, Manage and Allow" on a roles screen).
- **Limits:** two 10-minute slices, one evaluator model (Haiku) and one run each; "attribution 1 to 5" is large enough to trust, the smaller deltas are within the single-writer noise floor recorded in the ninth proxy experiment. Visual cost: about 76 Sol calls per 10 minutes of video (about 4 minutes wall clock), which scales to the 160-frame cap.

## Grounding, portal honesty, and long-job requeue (2026-12-28)

**Decision.** Keep the owner-chosen claim gate for decisions, risks and concepts. Do not re-adopt rejected prompt experiments (longer summaries, conditions list, stricter tentative wording, coverage-pass/anti-padding) without a new live measurement. Staging Cognito for the portal stays an owner decision.

**Verified by failing tests, then green:**
- A figure label plus value must ground against the cited line (`Revenue grew 15%` is dropped on `Revenue fell 15 percent`).
- A speaker name is kept only when that voice spoke a cited line, unless the picture or a person already named the voice.
- Answer check uses `start_ms >= asked` and excludes the asked span, matching digest grounding.
- Portal reads throw on MCP `isError`, including JSON `{"error":"..."}` bodies. Writes use the same path.
- A finished meeting is not analysed again unless a reindex asked for it.
- A Fargate task that never sees the meeting row puts the id back on `WORK_QUEUE_URL`.

**Live portal (localhost:3000):** Settings shows Bedrock / NIM / Groq / OpenRouter and Sonic / Fish Audio / ElevenLabs; Groq reveals 20B and 120B; Fish and ElevenLabs keys report saved. Restored Bedrock + Sonic after the check. Opening the stored meeting shows `Meeting not found.` rather than a blank success: the row is subject `portal` from 2026-10-20, and local auth bypass reads as `local-dev`.

**Still open:** completeness stuck at 3; claim-gated walkaway; coverage leftover-speech auto-omit; staging portal Origin/Host auth; S3 writes without If-Match; `/v1` CORS `*`; no rate limit; object_key BOLA; local meeting subject mismatch; disconnect notice not live-verified because stopping the API also stopped the local supervisor and portal.

## Coverage honesty, local subject, and integration bounds (2026-12-28)

**Decision.** Leftover speech is a coverage gap, not a fabricated filler omission. Local loads remap a `portal` row to `local-dev`. Shared `derivatives/` fixture keys stay submittable; `uploads/` keys and playback copies do not. S3 ledger writes use If-Match / If-None-Match. `/v1` echoes the request Origin only when it is on the MCP allow list. MCP `tools/call` and `/v1` share a per-subject minute limit (`QUOTIENT_RATE_LIMIT`, default 600) and return `Retry-After: 60` on 429. Claim gating and staging Cognito stay owner decisions. Rejected prompt experiments stay rejected.

**Verified:** worker 401 passed, 1 skipped; API 99; Jev 22; contracts 11; portal 142; tsc clean. Live: home lists the Kollab meeting; the meeting page opens as Needs a check, 1 h 21 min, 3 speakers; Settings still Bedrock + Sonic with Groq, OpenRouter, Fish and ElevenLabs keys saved.

**Still open:** completeness stuck at 3 (needs a live confirming run); claim-gated walkaway; staging portal Origin/Host auth; S3 412 retry after a lost race; CORS allow-list rather than Origin echo; disconnect notice live-unverified; git commit/push blocked on this host.

## CORS allow-list, Retry-After, and disconnect (2026-12-28)

**Decision.** `/v1` echoes a request Origin only when that Origin is already on the MCP allow list. A 429 from `/v1` or `tools/call` includes `Retry-After: 60`. Claim gating and staging Cognito stay owner decisions.

**Verified:** live OPTIONS from `http://127.0.0.1:3000` returns that Origin; live OPTIONS from `https://evil.example` returns no `Access-Control-Allow-Origin`. After restart the Kollab meeting still opens as Needs a check, 1 h 21 min, 3 speakers, and Settings stays Bedrock + Sonic with Groq, OpenRouter, Fish and ElevenLabs keys saved. With the API down and the portal restarted alone, the meeting page shows `Quotient is disconnected. Check your connection and try again.` and a Try again button. Suites: worker 402 passed, 1 skipped; API 99; Jev 22; contracts 11; portal 142; tsc clean.

**Still open:** completeness stuck at 3 (needs a live confirming run); claim-gated walkaway; staging portal Origin/Host auth; SQS ACK before Fargate sees the meeting; git commit/push blocked on this host.

## Lambda waits for the meeting row (2026-12-28)

**Decision.** The SQS handler waits until the stored meeting row is visible before `RunTask`. If the row never appears, the handler raises so the queue retries. Architecture gaps G1 and G3 now describe the S3 ledger and `task_runner.py`.

**Verified:** `tests/worker/test_long_job.py` 12 passed, including a missing row that does not start Fargate and a late row that starts Fargate only after it appears. Worker suite 404 passed, 1 skipped.

## Stored upload cap (2026-12-28)

**Decision.** Submit and ingest refuse a stored recording over 5 GB or a transcript over 50 MB. The signed PUT still does not bind Content-Length; the stored object and the download copy are the enforcement points.

**Verified:** worker 406 passed, 1 skipped; API 101; Jev 22; contracts 11; portal 142; tsc clean. Live meeting still opens; Settings stays Bedrock + Sonic with Groq, OpenRouter, Fish and ElevenLabs keys saved.

## Speaker names from reported speech (2026-12-28)

**Decision.** Without a known name, a walkaway speaker name is kept only when that voice says the name on a cited line that is not solely reported speech, or when another voice addresses them by that name and they then speak a cited reply. "Jamie said the deadline moved" does not name the speaker Jamie, and it does not count as addressing the next voice either. Address-and-reply still names Dr. Casserly.

## Several-speaker action owners (2026-12-28)

**Decision.** When several voices spoke the cited lines, a named owner is kept only when that voice made a first-person promise in those lines. Otherwise no owner is stated. A requester or bystander who merely spoke a cited line is not the owner, and a unique "i can" match is not used to invent one. The API applies the same rule at read time, so a stored meeting stops naming that requester without a new analysis.

**Verified:** worker 408 passed, 1 skipped; API 101; Jev 22; contracts 11; portal 142; tsc clean. Live Kollab overview now shows No owner named on "Book the recurring Tuesday and Friday Kollab reviews" and on "Provide the link and login"; promised owners Liam Le and Bill Kollatos stay.

## Reported speech and decided-by (2026-12-28)

**Decision.** A speaker name is reported speech when a reporting verb appears later in the same sentence, not only in the next 24 characters. `decided_by` is kept only when one voice spoke the cited lines. The API applies the decided-by rule at read time.

**Verified:** worker 410 passed, 1 skipped; API 102; Jev 22; contracts 11; portal 142; tsc clean. Live meeting still opens Needs a check. Settings stays Bedrock + Sonic with Groq, OpenRouter, Fish and ElevenLabs keys saved.

## Long-meeting open and the rate limit (2026-12-28)

**Decision.** The default per-subject minute ceiling is 600, not 120. Kollab stores 2906 spans, so one portal open is `get_meeting` plus 59 `read_graph` pages. Two opens filled the old 120 window, and the next reload returned 429. The portal now waits `Retry-After` once and, if the limit still holds, says to wait a minute instead of blaming the connection.

**Verified:** live reload after two opens showed `This meeting could not be opened. Check your connection and reload the page.` with two `/mcp` 429s. `test_default_rate_limit_allows_two_reads_of_a_long_meeting` failed red on the third allow, then passed after the default moved to 600. Portal `friendlyError("Too many requests.")` failed red, then passed. After restart, 130 live `get_meeting` calls all returned 200, and three Kollab opens in one minute all loaded Needs a check, 1 h 21 min, 3 speakers, with No owner named on the booking and link actions. Settings stays Bedrock + Sonic; Groq, OpenRouter, Fish Audio and ElevenLabs keys remain saved. Suites: worker 411 passed, 1 skipped; API 103; Jev 22; contracts 11; portal 142; tsc clean.

## Cancel stops remaining Pegasus windows (2026-12-28)

**Decision.** A cancelled meeting stops Pegasus before the next upload, invoke, or length continuation. Diarization and frame reading already received `should_stop`; the visual scan did not.

**Verified:** `test_cancelling_stops_remaining_pegasus_windows` failed red (`DID NOT RAISE AnalysisCancelled`), then `tests/worker/test_pegasus.py` 4 passed. The converter timeout test still raced SIGKILL reaping: 2 of 20 diagnostic runs found the grandchild alive immediately and gone 0.5 s later. The test now waits for that pid to disappear. Worker suite 411 passed, 1 skipped.

## Speaker names stay with the same person after voices are renumbered (2026-12-28)

**Decision.** A typed speaker name, a remembered merge, and a stored identity are matched to the new voices by turn overlap when a re-analysis renumbers them. A display copied from an old span id is kept only when that overlap says the line still belongs to the same person.

**Verified:** `test_a_typed_name_stays_on_the_same_person_when_voices_are_renumbered` failed red (`known_names` stayed `{'spk_0': 'Priya Nair'}` after the new first voice was `spk_1`). `test_a_merge_follows_the_same_people_when_voices_are_renumbered` failed red (`['spk_0', 'spk_0']` instead of `['spk_1', 'spk_1']`). `test_a_copied_line_name_does_not_follow_a_reused_span_onto_another_person` failed red because the reused span id kept Priya Nair. After the overlap remap, `tests/worker/test_speaker_lock.py` 6 passed. Suites: worker 414 passed, 1 skipped; API 103; Jev 22; contracts 11; portal 142; tsc clean. After restart the Kollab meeting still opens as Needs a check, 1 h 21 min, 3 speakers, with No owner named on the booking and link actions. Settings stays Bedrock + Sonic with Groq, OpenRouter, Fish and ElevenLabs keys saved.

## Corrected transcript lines survive a new span id (2026-12-28)

**Decision.** A text correction is replayed onto the new span that covers the same time when a re-analysis gives that line a new id. The stored revision then uses the new id.

**Verified:** `test_a_corrected_line_survives_when_reanalysis_changes_the_span_id` failed red (`hello there` instead of `hello there, Priya`). After the overlap remap, that test and the earlier same-id correction test passed. Worker suite 415 passed, 1 skipped.

## Resource reads share the MCP rate limit (2026-12-28)

**Decision.** `resources/read` counts toward the same per-subject minute ceiling as `tools/call`. A short task TTL still does not free a running concurrent slot.

**Verified:** `test_mcp_resources_read_is_rate_limited_per_subject` failed red (third read returned 200). `test_a_short_ttl_does_not_free_a_running_concurrent_slot` passed: eight working submits with a 1-second TTL still refused the ninth. API suite 105 passed. After restart the Kollab meeting still opens as Needs a check, 1 h 21 min, 3 speakers, and the recording loads for playback.

## One-line speaker names and Mermaid integrity (2026-12-28)

**Decision.** A name a person gave one line is replayed onto the new span that covers the same time when a re-analysis gives that line a new id. The downloaded brief loads the pinned Mermaid UMD build with Subresource Integrity.

**Verified:** `test_a_one_line_rename_survives_when_reanalysis_changes_the_span_id` failed red (`None` instead of `Guest`). `test_brief_exports_render_markdown_and_mermaid` failed red because the page still loaded the ESM stub with no integrity hash. After the fixes, worker suite 416 passed, 1 skipped; API suite 105 passed. The live Kollab brief already draws its diagram as inline SVG, so that download does not load the CDN script.

## JWKS lookup no longer stalls other requests (2026-12-28)

**Decision.** Cognito token verification still waits for the key set, but that wait runs on a worker thread. A slow identity provider no longer blocks `/health` or any other request on the same process.

**Verified:** `test_a_slow_jwks_fetch_does_not_stall_health` failed red: `/health` waited 1.507 seconds behind a 1.5 second key-set lookup. After moving verification off the request loop, the API suite passed: 106.

## Portal diagrams use DOMPurify (2026-12-28)

**Decision.** A drawn diagram is sanitised with DOMPurify and the SVG profile before it is inserted. The old hand-written filter kept `<set attributeName="onclick">`.

**Verified:** the new portal test failed red because the cleaned SVG still contained `<set`. After the DOMPurify change, that test passed and the portal suite passed: 143.

## Cancel stops waiting on the Pegasus call already in flight (2026-12-28)

**Decision.** Cancel still lets the current Pegasus HTTP call finish in the background, but the analysis no longer waits for that call before it stops.

**Verified:** `test_cancelling_does_not_wait_for_the_pegasus_call_already_in_flight` failed red: the cancel never raised and the call ran for about two seconds. After the wait loop, that test and the earlier remaining-window cancel test passed.

## Cancel closes the Pegasus HTTP call already in flight (2026-12-28)

**Decision.** A cancelled meeting now closes the Bedrock socket for the Pegasus call that is already outstanding, including while the status line has not arrived yet.

**Verified:** `test_a_cancelled_invoke_closes_the_http_call_already_in_flight` failed red: the post waited about two seconds and then saw the server hang up, without raising `AnalysisCancelled`. After holding the connection socket and closing it on cancel, that test passed.

## Cancel closes the Converse call already in flight (2026-12-28)

**Decision.** A cancelled meeting now passes the stop flag into Converse, so the same socket close used for Pegasus also ends the reasoning call already outstanding.

**Verified:** `test_cancelling_does_not_wait_for_the_converse_call_already_in_flight` failed red: `complete()` ignored cancel and waited about two seconds. `test_respond_forwards_cancel_into_the_http_post` failed red because `respond()` did not pass the stop flag into `_post`. After the wiring, both tests passed and the worker suite passed: 420 passed, 1 skipped.

## Cancel closes Groq, OpenRouter, and NIM calls already in flight (2026-12-28)

**Decision.** A cancelled meeting now closes the HTTP socket for a Groq, OpenRouter, or NIM call that is already outstanding, the same way Bedrock Converse and Pegasus calls close.

**Verified:** `test_a_cancelled_chat_call_closes_the_http_call_already_in_flight` and `test_a_cancelled_nim_call_closes_the_http_call_already_in_flight` failed red: `respond()` did not accept cancel, and the hanging call kept retrying. After both transports forwarded the stop flag into the shared HTTP open, those tests passed.

## Cancel closes Fish and ElevenLabs calls already in flight (2026-12-28)

**Decision.** A cancelled meeting now closes the HTTP socket for a Fish Audio or ElevenLabs chunk that is already outstanding. A cancelled chunk is no longer stored as missing speech.

**Verified:** `test_a_cancelled_fish_call_closes_the_http_call_already_in_flight`, `test_a_cancelled_elevenlabs_call_closes_the_http_call_already_in_flight`, and `test_cancelled_chunk_transcription_is_not_stored_as_missing_speech` failed red: cancel did not raise `AnalysisCancelled`. After both clients used the shared cancellable HTTP open, and chunk transcription re-raised cancel, those tests passed. The Bedrock invoke abort test now starts its cancel clock only after the local server has the request, because IAM signing can take longer than 0.2 s. The converter timeout test waits until the grandchild pid exists before the timeout reaps the group.

## Cancel stops the frame reader and the walkaway (2026-12-28)

**Decision.** A cancelled meeting now stops remaining frame reads, passes the stop flag into the vision call already in flight, and lets a cancelled walkaway leave the quality loop instead of being stored as a missing digest.

**Verified:** `test_cancelling_stops_the_frame_reader_instead_of_skipping_the_rest`, `test_cancelling_does_not_wait_for_the_frame_call_already_in_flight`, and `test_a_cancelled_walkaway_is_not_skipped_as_a_missing_digest` failed red: cancel did not raise `AnalysisCancelled`. After the frame reader and digest path re-raised cancel, those tests passed and the worker suite passed: 428 passed, 1 skipped.

## Opening a meeting no longer says the recording is missing (2026-12-28)

**Decision.** While the player is still resolving the playback URL, the empty player keeps “Loading the recording…”. It says the recording is unavailable only after that resolve finishes with no URL.

**Verified:** live Kollab open showed “The recording isn't available for playback.” for about 700 ms after the speakers appeared, then the video loaded. `a meeting that is still opening the recording does not say playback is missing` failed red: the empty-player copy returned the unavailable sentence while the URL was still resolving. After the copy waited for resolve, that test passed and the portal suite passed: 145.

## Cancel stops Jev ranking and review sort (2026-12-28)

**Decision.** A cancelled meeting now stops Jev walkaway ranking and review-queue sorting, and closes the Jev HTTP call already in flight. A cancelled sort is no longer stored as a Jev miss that keeps the original order.

**Verified:** `test_a_cancelled_review_sort_is_not_kept_as_the_original_order` failed red: `apply_order` swallowed `AnalysisCancelled` and kept the original queue. `test_a_cancelled_walkaway_rank_is_not_left_in_the_original_order` failed red: `rank_digest` ignored the stop flag and ranked anyway. `test_a_cancelled_jev_call_closes_the_http_call_already_in_flight` failed red: the client wrapped the closed socket as `JevFailed`. After Jev used a cancellable HTTP open and the quality loop passed the stop flag into rank and sort, those tests passed. Jev suite: 25 passed. Worker suite: 428 passed, 1 skipped.

## Cancel stops identity fusion (2026-12-28)

**Decision.** A cancelled meeting now stops identity fusion instead of treating the cancelled model call as a miss and finishing projection.

**Verified:** `test_a_cancelled_identity_fusion_is_not_treated_as_a_model_miss` failed red: fusion printed `identity model fusion fallback: AnalysisCancelled` and returned names. After fusion re-raised cancel, that test passed. Worker suite: 429 passed, 1 skipped.

## Cancel stops diarization instead of dropping speakers (2026-12-28)

**Decision.** A cancelled meeting now stops diarization with `AnalysisCancelled`. A cancelled diarizer is no longer treated as a meeting with no speakers.

**Verified:** `test_a_cancelled_diarizer_is_not_treated_as_missing_speakers` failed red: cancel printed `diarization skipped: cancelled` and returned `None`. After cancel raised, that test passed. A timeout still skips diarization.

## Identity projection no longer stalls cancel (2026-12-28)

**Decision.** Projection no longer holds the meeting lock across identity fusion. A finished analysis can check cancel, and a person can stop the meeting while names are still being fused. The meeting stays working until fusion finishes, so cancel is not refused as already finished.

**Verified:** `test_identity_projection_finishes_when_the_reasoner_checks_cancel` failed red: projection did not finish within 2 s because the reasoner's cancel check waited on the lock projection already held. `test_cancel_during_identity_fusion_does_not_wait_for_the_model` failed red: cancel did not return within 1 s. After projection released the lock during fusion, both tests passed. Worker suite: 432 passed, 1 skipped.

## Cancel stops context conversion and Sonic close (2026-12-28)

**Decision.** A cancelled meeting now stops a context-document conversion already in flight, and it does not wait out Sonic session close. A cancelled context load is no longer treated as unread reference material that lets analysis continue.

**Verified:** `test_a_cancelled_converter_is_not_waited_out` failed red: `to_markdown` did not accept `should_stop`. `test_a_cancelled_context_load_is_not_skipped_as_unread` failed red: `_load_context` printed `context skipped: AnalysisCancelled` and returned. `test_cancelling_does_not_wait_for_sonic_close` failed red: close waited 3 s and did not raise. After conversion polled stop and killed the process group, context load re-raised cancel, and Sonic close ran on a side thread, those tests passed. Worker suite: 435 passed, 1 skipped.

## Cancel stops transcript ingest and tool handlers (2026-12-28)

**Decision.** A cancelled meeting now stops HTML transcript conversion and transcript ingest. A cancelled tool handler is no longer treated as a missing result that lets the walkaway keep asking the model.

**Verified:** `test_a_cancelled_html_transcript_is_not_waited_out` failed red: `parse_transcript` ignored cancel and the converter kept running. `test_a_cancelled_transcript_ingest_does_not_keep_reading` failed red: `_ingest_transcript` finished a cancelled meeting. `test_a_cancelled_tool_handler_is_not_treated_as_a_missing_result` failed red: `complete_with_tools` swallowed `AnalysisCancelled`. After transcript ingest passed the stop flag and the tool loop re-raised cancel, those tests passed. Worker suite: 438 passed, 1 skipped.

## Cancel stops a stored-object download (2026-12-28)

**Decision.** A cancelled meeting now stops copying a recording, transcript, or context file from storage. The partial copy is removed, and cancel is not reported as a missing recording.

**Verified:** `test_a_cancelled_download_stops_before_the_object_is_fully_copied` failed red: `download` ignored cancel and kept reading. `test_a_cancelled_fetch_is_passed_into_the_download` failed red: `open_source` did not pass the stop flag. After download checked stop between chunks and ingest passed that flag, those tests passed. Worker suite: 440 passed, 1 skipped.

## Cancel stops media prepare and a cancelled reindex rebuild (2026-12-28)

**Decision.** A cancelled meeting now stops PCM extraction, silence detection, ffprobe, frame extract, window cut, and S3 upload. A cancelled reindex no longer treats reconstruction cancel as a failed rebuild and starts a full assemble.

**Verified:** `test_a_cancelled_pcm_extract_is_not_waited_out` failed red: `write_pcm` ignored cancel and waited on ffmpeg. The silence, probe, frame-extract, upload, and window-cut cancel tests failed the same way. `test_a_cancelled_reindex_does_not_rebuild_the_meeting_from_scratch` covers reconstruction cancel leaving `_run_meeting` instead of falling back to assemble. After those media steps polled stop and killed the process group, and reconstruction re-raised cancel, those tests passed. Worker suite: 447 passed, 1 skipped.

## Credential export no longer stalls signing (2026-12-28)

**Decision.** A hung `aws configure export-credentials` now times out after 4 seconds and signing falls back to the bearer key, instead of holding the credential lock with no limit.

**Verified:** `test_a_hung_credential_export_does_not_stall_signing` failed red: `iam_credentials` was still blocked after 5 s. After the CLI export gained a 4 s timeout, that test passed. Worker suite: 448 passed, 1 skipped.

## Reindex no longer borrows another recording's voices (2026-12-28)

**Decision.** A reindex that has to rebuild turns now replays only the diarization cache keyed by this owner, this recording's audio, and the diarizer settings. It no longer takes the first cached turn list whose last time is within 15 seconds of this meeting.

**Verified:** `test_reindex_does_not_attach_another_recordings_voices_by_duration` failed red: reconstruction attached `spk_9` from a foreign cache file matched only by duration. After lookup used the owner-and-audio cache key, that test passed. `test_reindex_replays_this_recordings_cached_voices` keeps the matching cache. The stored Kollab row has no turns and 148 speech spans without a voice id; several leftover cache files end within 15 seconds of that recording, so the old scan could have attached the wrong voices. Worker suite: 450 passed, 1 skipped.

## Missing model access fails the meeting (2026-12-28)

**Decision.** A denied or unconfigured model call now fails the meeting. It is no longer retried as a bad window, stored as a missing walkaway, skipped as an unread frame, stored as a failed Pegasus window, or treated as an identity-fusion miss.

**Verified:** `test_missing_model_access_is_not_skipped_as_a_missing_digest` failed red: a reindex-style quality run with existing claims swallowed `NotInvocable` and published without a digest. `test_missing_pegasus_access_is_not_stored_as_a_failed_window`, `test_missing_frame_model_access_is_not_skipped_as_an_unread_frame`, and `test_missing_identity_model_access_is_not_treated_as_a_model_miss` failed the same way on their paths. After those paths re-raised `NotInvocable`, the tests passed. Worker suite: 455 passed, 1 skipped.

## Missing model access names the missing service (2026-12-28)

**Decision.** A meeting that fails because a model is denied, missing, unconfigured, or exhausted now tells the person which access is missing. It no longer says only “The analysis could not be completed. Please try again.”

**Verified:** `_public_failure(NotInvocable(..., "AccessDeniedException"))` returned the generic retry sentence. `test_missing_model_access_is_not_reported_as_a_generic_retry` failed red on that sentence. After the closed access codes mapped to plain sentences, that test passed. The portal keeps those sentences: `a missing-model failure keeps the server sentence` failed red with “Something went wrong. Please try again.” Worker suite: 456 passed, 1 skipped. Portal suite: 146 passed.

## Unavailable and unpinned models name the missing model (2026-12-28)

**Decision.** A meeting that fails because the model id is rejected, the prompt role is unpinned, or the model is not ready yet now tells the person what to do. It no longer says only “The analysis could not be completed. Please try again.”

**Verified:** `_public_failure(NotInvocable(..., "ValidationException"))` returned the generic retry sentence. `test_an_unavailable_or_unpinned_model_is_not_reported_as_a_generic_retry` failed red on that sentence. After those closed codes mapped to plain sentences, that test passed. The portal keeps the new not-ready sentence: `a missing-model failure keeps the server sentence` failed red with “Something went wrong. Please try again.” Worker suite: 457 passed, 1 skipped. Portal suite: 146 passed.

## Cancel stops a Groq, OpenRouter, or NIM rate wait (2026-12-28)

**Decision.** A cancelled meeting no longer waits out a full per-key rate window on Groq, OpenRouter, or NIM. The wait now stops as soon as the meeting is cancelled.

**Verified:** A Groq call whose key had already used its minute waited 60.065 s and then continued, even after cancel was set at 0.2 s. `test_a_cancelled_chat_call_does_not_wait_out_the_rate_window` and `test_a_cancelled_nim_call_does_not_wait_out_the_rate_window` failed red with `DID NOT RAISE AnalysisCancelled`. After the wait polled the stop flag, both tests passed, and the same Groq reproduction cancelled in 0.222 s. Worker suite: 459 passed, 1 skipped.

## Cancel stops a Bedrock retry backoff and a Jev Retry-After wait (2026-12-28)

**Decision.** A cancelled meeting no longer waits out a Bedrock 500 backoff or a Jev Retry-After pause. Both waits now stop as soon as the meeting is cancelled.

**Verified:** After the first Bedrock 500, cancel waited 1.809 s and then stopped. After a Jev 429 with Retry-After 5, cancel waited 5.001 s. `test_a_cancelled_bedrock_retry_does_not_wait_out_the_backoff` failed red at 2.02 s. `test_a_cancelled_jev_retry_does_not_wait_out_retry_after` failed red at 5.01 s. After both waits polled the stop flag, those tests passed, and the reproductions cancelled in 0.719 s and 0.217 s. Worker suite: 460 passed, 1 skipped. Jev suite: 26 passed.

## Cancel stops a Sonic frame-pace wait (2026-12-28)

**Decision.** A cancelled meeting no longer waits out a Sonic frame-pace sleep. The wait now stops as soon as the meeting is cancelled. When no stop flag is set, the client still sleeps the full 32 ms pace once, so the existing clock tests keep the same recorded sleeps.

**Verified:** With a frozen clock, the unfixed client slept a growing pace delay and cancelled only after 2.039 s, even though stop was set at 0.3 s. `test_a_cancelled_sonic_stream_does_not_wait_out_the_frame_pace` failed red at 2.04 s. After the pace wait polled the stop flag in 50 ms slices, that test passed. Sonic suite: 21 passed. Worker suite: 461 passed, 1 skipped. Portal suite: 146 passed. Typecheck clean.

## Cancel does not wait for sibling workers (2026-12-28)

**Decision.** When one parallel worker is cancelled, the pool now raises immediately. It no longer waits for the other workers to finish. Those siblings still see the stop flag and stop on their own.

**Verified:** A cancelled worker beside a 2 s sibling raised `AnalysisCancelled` only after 2.004 s. `test_a_cancelled_worker_does_not_wait_for_its_siblings` failed red at 2.01 s. After the pool dropped queued work and returned the cancel at once, that test passed, and the same reproduction cancelled in 0.103 s. Worker suite: 463 passed, 1 skipped.

## A hung purge CLI no longer waits forever (2026-12-28)

**Decision.** Purge now gives each AWS CLI read and write 60 seconds. A hung `get-object` or `put-object` raises instead of holding the operator command with no limit.

**Verified:** A hung fetch waited 3.006 s and then continued. `test_a_hung_purge_fetch_does_not_wait_forever` failed red at 3.00 s. `test_a_hung_purge_store_does_not_wait_forever` failed red with `purge waited out the hung aws cli`. After both calls gained a 60 s timeout, those tests passed. Purge suite: 7 passed. Worker suite: 465 passed, 1 skipped.

## A long-job crash names missing model access (2026-12-28)

**Decision.** A Fargate task that fails outside `_analyze` now stores the same public failure sentence the analysis path uses. A denied model call no longer becomes “The analysis could not be completed. Please try again.”

**Verified:** A task-runner crash with `NotInvocable(..., "AccessDeniedException")` stored the generic retry sentence. `test_a_missing_model_outside_the_analysis_is_not_reported_as_a_generic_retry` failed red on that sentence. After the crash path used `_public_failure`, that test passed, and the same reproduction stored the sign-in sentence. Long-job suite: 13 passed. Worker suite: 466 passed, 1 skipped.

## Cancel stops the next quality stage (2026-12-28)

**Decision.** A cancelled quality run now raises as soon as the stop flag is set. It no longer starts the next stage and treat the cancel as a missing answer.

**Verified:** After the first claim call set the stop flag, the unfixed run still started coverage and printed `coverage supplement batch 1: no answer for 1 spans`. `test_a_cancelled_quality_run_does_not_start_the_next_stage` failed red because `Checking transcript coverage` was in the stage list. After each stage and model call raised `AnalysisCancelled` on stop, that test passed, and the same reproduction cancelled after the claim call without starting coverage. Worker suite: 467 passed, 1 skipped.

## Reindex recovers missing turns from this recording (2026-12-28)

**Decision.** When a recording meeting has no stored turns, a reindex now diarizes that recording again, maps the new voices onto the ids already on the labeled lines, and fills only the unlabeled lines that overlap a recovered turn. The recovered turns are cached, so the next reindex replays them. A line that still overlaps no turn stays unnamed.

**Verified:** `test_reindex_diarizes_again_when_stored_turns_are_missing` failed red because the second line stayed unnamed. `test_reindex_caches_a_fresh_diarization_and_keeps_the_existing_voice_ids` failed red because the second reconstruct diarized again. After the reconstruct path diarized, remapped, and cached, both tests passed. A stored Kollab reconstruct then recovered 1,233 turns and 14 voices. The 148 unlabeled lines stayed unlabeled: 146 of them sit in gaps between labeled lines, and none of those 148 overlapped a recovered turn. A second reconstruct replayed the cache and returned the same 1,233 turns. Worker suite: 469 passed, 1 skipped.

## A denied AWS sign-in names the sign-in (2026-12-28)

**Decision.** A denied or expired AWS call now tells the person to sign in again. It no longer asks for a blind retry when the failure arrived as `AccessDeniedException`, `UnrecognizedClientException`, `HTTP401`, or `HTTP403`.

**Verified:** `_public_failure` returned the generic retry sentence for those four failures. `test_a_denied_aws_sign_in_is_not_reported_as_a_generic_retry` failed red on the generic sentence. After those codes mapped to the sign-in sentence, that test passed. Worker suite: 470 passed, 1 skipped.

## A missing analysis contract is not a missing recording (2026-12-28)

**Decision.** A missing contract registry now says the analysis contracts are not available. It no longer says the recording could not be found.

**Verified:** `_public_failure(RegistryMissing("meeting.digest.v1"))` returned `The recording could not be found.` `test_a_missing_registry_is_not_reported_as_a_missing_recording` failed red on that sentence. After `RegistryMissing` was mapped before the recording fallback, that test passed. Worker suite: 471 passed, 1 skipped. Portal suite: 146 passed. Typecheck clean.

## A busy, oversized, or mis-pinned analysis names the condition (2026-12-28)

**Decision.** An oversized prompt, a busy model host, a temporary outage, and a pin mismatch now name that condition. They no longer ask for a blind retry.

**Verified:** Those four failures returned `The analysis could not be completed. Please try again.` `test_a_busy_or_oversized_analysis_is_not_reported_as_a_generic_retry` failed red on the oversized sentence. After the mapping, that test passed. Worker suite: 472 passed, 1 skipped. Portal suite: 146 passed. Typecheck clean.

## A model-host outage or skipped pass names the condition (2026-12-28)

**Decision.** After retries, a model-host 500, 502, 503, or 529, an `InternalServerException`, and a `ModelErrorException` now name a temporary outage. A skipped required lens pass now says the analysis did not finish every required pass. Neither asks for a blind retry.

**Verified:** Those failures returned `The analysis could not be completed. Please try again.` `test_a_model_host_outage_or_skipped_pass_is_not_reported_as_a_generic_retry` failed red on the host sentence. After the mapping, that test passed. Worker suite: 473 passed, 1 skipped. Portal suite: 146 passed. Typecheck clean.

## A storage outage is not a missing recording (2026-12-28)

**Decision.** A missing stored object still says the recording could not be found. Any other storage read failure now says the recording could not be read from storage. The download no longer wraps an outage as `FileNotFoundError`.

**Verified:** A storage `InternalError` raised `FileNotFoundError: the uploaded recording could not be read from storage`, and `_public_failure(StorageUnavailable(...))` returned `The analysis could not be completed. Please try again.` `test_a_storage_outage_is_not_reported_as_a_missing_recording` failed red on both routes. After the split, those tests passed. Worker suite: 475 passed, 1 skipped. Portal suite: 146 passed. Typecheck clean.

## An empty recording is not a missing recording (2026-12-28)

**Decision.** An empty stored recording now says the recording is empty. A missing file still says the recording could not be found.

**Verified:** `_public_failure(FileNotFoundError("the uploaded recording is empty"))` returned `The recording could not be found.` `test_an_empty_recording_is_not_reported_as_a_missing_recording` failed red on that sentence. After the mapping, that test passed. Worker suite: 476 passed, 1 skipped. Portal suite: 146 passed. Typecheck clean.

## A cancelled analysis is not recorded as a failure (2026-12-28)

**Decision.** `AnalysisCancelled` is not a meeting failure. `_analyze` now leaves the row as cancel already wrote it. A cancelled first run is no longer marked failed, and a cancelled reindex no longer stores a generic reindex error.

**Verified:** A working meeting whose analysis raised `AnalysisCancelled` ended `failed` with `The analysis could not be completed. Please try again.` A working reindex that raised the same error stored that sentence as `reindex_error`. `test_a_cancelled_analysis_is_not_recorded_as_a_failure` and `test_a_cancelled_reindex_is_not_recorded_as_a_failed_reindex` failed red on those outcomes. After `_analyze` returned on `AnalysisCancelled`, both tests passed. Worker suite: 478 passed, 1 skipped. Portal suite: 146 passed. Typecheck clean.

## A lens that opens another meeting's span fails closed (2026-12-28)

**Decision.** A lens that opens a span whose `meeting_id` is not this meeting, or that calls a tool other than `open_span`, now fails the meeting. It is no longer skipped as `not_evaluated`. Model schema misses are still retried in `_once` and can still become `not_evaluated`. A foreign-span failure now names the foreign evidence. Any other rejected analysis output now names the required format.

**Verified:** A lens opening a span from meeting `other` returned every dimension as `not_evaluated`. `test_a_lens_that_opens_another_meetings_span_fails_closed` failed red with `DID NOT RAISE SchemaRejected`. After `_BudgetModel.complete` re-raised `SchemaRejected`, that test passed. `_public_failure(SchemaRejected("evidence span meeting_id does not match this meeting"))` returned the generic retry sentence; `test_a_foreign_evidence_span_is_not_reported_as_a_generic_retry` failed red on that sentence, then passed after the mapping. Worker suite: 480 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## Missing Fish or ElevenLabs access is not stored as missing speech (2026-12-28)

**Decision.** A Fish or ElevenLabs chunk that fails because the key is missing, or because every key was exhausted, now fails the meeting. It is no longer stored as an omitted speech span.

**Verified:** `transcribe_chunks` with `NotInvocable("scribe", "fish-unavailable")` returned one omitted speech span. `test_missing_speech_access_is_not_stored_as_missing_speech` failed red with `DID NOT RAISE NotInvocable`. After the chunk loop re-raised `NotInvocable`, that test passed. Worker suite: 481 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## A missing Groq or OpenRouter key fails the meeting (2026-12-28)

**Decision.** A missing Groq or OpenRouter key now fails the meeting. It is no longer retried and skipped as a missing walkaway, chart, lens, frame, or screen reading.

**Verified:** A quality run whose model raised `ChatUnavailable("No Groq key is configured.")` skipped the digest and the chart and returned a gate result. `test_a_missing_chat_key_is_not_skipped_as_a_missing_digest` failed red with `DID NOT RAISE ChatUnavailable`. After `ChatUnavailable` was re-raised with `NotInvocable`, that test passed. Worker suite: 482 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## A missing NIM key fails the meeting (2026-12-28)

**Decision.** A missing NVIDIA NIM key now fails the meeting. It is no longer retried and skipped as a missing walkaway, chart, lens, frame, or screen reading.

**Verified:** A quality run whose model raised `NimUnavailable("No NVIDIA NIM key is configured.")` skipped the digest and the chart and returned a gate result. `test_a_missing_nim_key_is_not_skipped_as_a_missing_digest` failed red with `DID NOT RAISE NimUnavailable`. After `NimUnavailable` was re-raised with `NotInvocable` and `ChatUnavailable`, that test passed. Worker suite: 483 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## A missing Bedrock key fails the meeting (2026-12-28)

**Decision.** Missing Bedrock credentials now fail the meeting and name the missing Bedrock access. They are no longer a generic retry, and a quality call no longer skips the walkaway when that failure arrives as `BedrockUnavailable`.

**Verified:** `_public_failure(RuntimeError("Bedrock API key is not configured"))` returned `The analysis could not be completed. Please try again.` `Transport()` with no key and no AWS credentials raised `RuntimeError`. A quality run whose model raised `BedrockUnavailable` skipped the digest and the chart. `test_a_missing_bedrock_key_is_not_reported_as_a_generic_retry`, `test_missing_bedrock_credentials_raise_bedrock_unavailable`, and `test_a_missing_bedrock_key_is_not_skipped_as_a_missing_digest` failed red on those outcomes. After the typed error, the mapping, and the re-raise, those tests passed. Worker suite: 486 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## A storage upload failure names the storage condition (2026-12-28)

**Decision.** An upload that fails because the AWS session expired, or because the credentials lack permission, now names the sign-in. An unreachable store or any other upload failure now says the recording could not be stored. A missing bucket or incomplete local storage keys now says storage is not set up. None of these ask for a blind retry, and none leak the CLI text.

**Verified:** Those six upload failures all returned `The analysis could not be completed. Please try again.` `test_a_storage_upload_failure_is_not_reported_as_a_generic_retry` failed red on the expired-session sentence. After the mapping, that test passed. Worker suite: 487 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## Nothing transcribed names the missing speech (2026-12-28)

**Decision.** When every transcription window is rejected and the last error is not a sign-in, timeout, or host failure, the meeting now says no speech could be transcribed. The portal keeps that sentence instead of replacing it with a generic failure. A wrapped Sonic 403 still names the sign-in.

**Verified:** `_public_failure(RuntimeError("nothing could be transcribed: vendor closed the stream"))` returned `The analysis could not be completed. Please try again.` The portal replaced `No speech could be transcribed from this recording. Check that it has clear audio and try again.` with `Something went wrong. Please try again.` `test_nothing_transcribed_is_not_reported_as_a_generic_retry` and the portal sentence test failed red on those outcomes. After the mapping and the portal allow-list, those tests passed. Worker suite: 488 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## A missing recording duration is recovered from streams or packets (2026-12-28)

**Decision.** If `format.duration` is missing, the clock now comes from the longest stream duration, then from the last packet time. The meeting fails only when no positive duration remains. A remaining duration miss, and a file with neither audio nor video, now say the file is not a readable recording.

**Verified:** A 3-second clip whose header duration was removed raised `ffprobe did not report a duration`. `readable_duration_ms(path, 0)` returned 0. Both duration failures returned the generic retry sentence. `test_a_missing_header_duration_uses_the_stream_clock`, `test_a_file_with_no_declared_duration_still_reads_packet_times`, and `test_a_missing_duration_is_not_reported_as_a_generic_retry` failed red on those outcomes. After stream and packet recovery, the same clip recovered 3000 ms from streams and 3195 ms from packets. Worker suite: 491 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## An unfinished picture scan names the unfinished analysis (2026-12-28)

**Decision.** When Pegasus keeps returning a length finish past the continuation ceiling, the meeting still fails closed. The public sentence now says the picture analysis did not finish, and the portal keeps that sentence.

**Verified:** A transport that always returned `finishReason: length` marked the scan incomplete. `_public_failure(RuntimeError("Pegasus length continuation did not finish"))` returned `The analysis could not be completed. Please try again.` The portal replaced the new sentence with `Something went wrong. Please try again.` `test_an_unfinished_picture_scan_is_not_reported_as_a_generic_retry` and the portal sentence test failed red on those outcomes. After the mapping and the portal allow-list, those tests passed. Worker suite: 493 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## Sonic HTTP/2 negotiation fails the meeting instead of reporting missing speech (2026-12-28)

**Decision.** An HTTP/2 negotiation failure is permanent. Sonic now fails the meeting on the first open instead of retrying every window. The public sentence says the analysis service is temporarily unavailable, including when the failure was wrapped as missing speech.

**Verified:** A transport that always raised `Bedrock did not negotiate HTTP/2 for Sonic` opened 6 times, then raised `nothing could be transcribed: Bedrock did not negotiate HTTP/2 for Sonic`. `_public_failure` of that wrapped error returned the no-speech sentence. `test_an_http2_negotiation_failure_fails_the_meeting_instead_of_retrying_windows` failed red on 6 opens. `test_an_http2_negotiation_failure_is_not_reported_as_missing_speech` failed red on the generic retry sentence. After the permanent check and the mapping, the same transport opened once and both public routes returned the unavailable sentence. Worker suite: 495 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## A spending-cap deny names the cap instead of a sign-in (2026-12-28)

**Decision.** An explicit `BedrockBudgetHardCapDeny` is no longer reported as a failed sign-in. Sonic keeps that marker on a 403, and the public sentence names the spending cap. A normal 403 still asks the person to sign in again. Lifting the cap remains the owner's decision.

**Verified:** A Sonic 403 whose body named `BedrockBudgetHardCapDeny` still raised `sonic HTTP 403: check the configured AWS identity...`. `_public_failure` of that deny, and of a Converse `AccessDeniedException` naming the same policy, returned the sign-in sentence. `test_sonic_budget_cap_deny_is_not_reported_as_a_sign_in_problem` and `test_a_budget_cap_deny_is_not_reported_as_a_sign_in_failure` failed red on those outcomes. The portal replaced the new sentence with `Something went wrong. Please try again.` After the Sonic marker, the mapping, and the portal allow-list, those tests passed. Worker suite: 497 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## A cancelled or failed analysis is no longer logged as completed (2026-12-28)

**Decision.** The long-job runner and the on-demand worker now read the stored meeting status after analysis. `ready` and `needs_review` still log a completed analysis. `cancelled` and `failed` log a stop with that status.

**Verified:** A cancelled meeting and a failed meeting both printed `long-job worker completed analysis` and the on-demand worker printed the same for a cancelled meeting. `test_a_cancelled_or_failed_analysis_is_not_logged_as_completed` and `test_the_handler_does_not_log_a_cancelled_analysis_as_completed` failed red on those lines. After the status check, a cancelled meeting logs `stopped analysis ... cancelled`, a failed meeting logs `failed`, and a ready meeting still logs `completed analysis`. Worker suite: 499 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## A queued claim in the brief names the review claim instead of a generic retry (2026-12-28)

**Decision.** When a queued claim enters the brief, the meeting now fails with a sentence that names that unpublished review claim. The earlier specific fail was overwritten by `_public_failure`, which treated the same `RuntimeError` as a generic retry.

**Verified:** `_public_failure(RuntimeError("a queued claim entered the brief"))` returned `The analysis could not be completed. Please try again.` `_analyze` of a meeting whose run raised that error stored the same generic sentence. `test_a_queued_claim_in_the_brief_is_not_reported_as_a_generic_retry` and `test_a_queued_claim_failure_keeps_its_sentence` failed red on those outcomes. The portal replaced the new sentence with `Something went wrong. Please try again.` After the mapping and the portal allow-list, those tests passed, and the same reproduction stored `The analysis published a claim that still needs review. Start the analysis again.` Worker suite: 501 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## A rejected portal chart no longer fails a finished analysis (2026-12-28)

**Decision.** Portal charts are an extra, the same as the quality-loop chart. If the worker table is rejected, the meeting keeps the walkaway and stores no charts.

**Verified:** `_project` of a finished analysis whose speech span ran from 2000 ms to 1000 ms raised `ChartRejected: span s1 interval is inverted`. The row stayed `working` and the digest stayed empty. `test_a_rejected_portal_chart_does_not_fail_a_finished_analysis` failed red on that raise. After the skip, the same projection stored `needs_review`, kept the digest, and stored no charts. Worker suite: 502 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## Portal chart projection no longer stalls cancel (2026-12-28)

**Decision.** Projection now builds the portal charts before it takes the meeting lock. A person can stop the meeting while that table is still being built. A rejected chart still stores no charts and keeps the walkaway.

**Verified:** A chart build that slept 1 s made `cancel` wait 1.022 s. `test_cancel_during_portal_charts_does_not_wait_for_the_table` failed red: cancel did not return within 0.5 s. After the charts were built before the lock, the same reproduction returned cancel in 0.001 s and the meeting stayed cancelled. Worker suite: 503 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## A portal chart with a missing span time no longer fails a finished analysis (2026-12-28)

**Decision.** Portal charts stay an extra. If the worker table cannot be built, including when a span has no start time, the meeting keeps the walkaway and stores no charts. Cancel still stops the meeting.

**Verified:** `_project` of a finished analysis whose speech span had `start_ms` `None` raised `TypeError: int() argument must be a string, a bytes-like object or a real number, not 'NoneType'`. The row stayed `working` and the digest stayed empty. `test_a_portal_chart_with_a_missing_span_time_does_not_fail_a_finished_analysis` failed red on that raise. After any chart failure stored no charts, the same projection stored `needs_review`, kept the digest, and stored no charts. Worker suite: 504 passed, 1 skipped. API: 106. Jev: 26. Contracts: 11. Portal: 146. Typecheck clean.

## A merged voice id still names the kept person (2026-12-28)

**Decision.** After identity fusion keeps one voice for a person, leftover ids in claims, findings, synthesis, gaps, omissions, charts, and the digest are rewritten to the kept id. The portal then names that person, including on gap reasons. A stored meeting does not need a reindex for that rename.

**Verified:** Live Kollab Evidence showed `Speaker 10 wants Maddie to tell Speaker 10 what Maddie likes and dislikes` and `Speaker hypothesis Speaker 1 will try it independently`. The stored claims were `spk_9 wants Maddie...` and `Speaker hypothesis spk_0 will try it independently`, while fusion had already merged those voices into Bill Kollatos and Liam Le. `project_meeting` left `spk_0` in the claim text. `test_a_merged_voice_id_still_names_the_kept_person` failed red on that leftover id. After the remap, the same projection rewrote the ids and the portal named the kept person. Gap reasons still showed `spk_2` and `Spk_4` until those rows were remapped and `readable()` named them. Live Evidence then showed `what Liam Le can do` and no raw `spk_` ids. Worker suite: 505 passed, 1 skipped. API: 107. Jev: 26. Contracts: 11. Portal: 148. Typecheck clean.

## A named person is not still called Speaker or a hypothesis (2026-12-28)

**Decision.** Once a voice id has become a settled name, Evidence and the brief drop a leading `Speaker` or `Speaker hypothesis` before that name. `The speaker` stays ordinary English. An unnamed voice still reads as `Speaker N`.

**Verified:** Live Kollab Evidence showed `Speaker hypothesis Liam Le will try it independently` and `Speaker Bill Kollatos proposes doing the activity every two or three days`. The stored claims were `Speaker hypothesis spk_0...` and `Speaker spk_1...`. `present.test.ts` failed red expecting `Liam Le will try it independently`. After `readable()` dropped the prefix, live Evidence showed `Liam Le will try it independently` and `Bill Kollatos proposes doing the activity every two or three days`, and `The speaker plans to deploy to a live system` stayed. The brief test failed red on `Speaker hypothesis Priya (lead)`. `project_meeting` then dropped the same prefix before a remaining voice id, so the projected claim is `spk_4 will try it independently`. Worker suite: 505 passed, 1 skipped. API: 107. Jev: 26. Contracts: 11. Portal: 148. Typecheck clean.

## The supporting evidence panel names the settled person (2026-12-28)

**Decision.** The evidence panel names a cited line the same way the transcript does: a typed label first, then the settled display name, then `Speaker N`. A voice the meeting already named is not shown as `Speaker N` just because nobody typed that name.

**Verified:** Live Kollab Evidence opened `Bill Kollatos proposes keeping the scope` and the panel showed `Speaker 9 · 29:54`. The cited span was `spk_8` with `speaker_display` `Bill Kollatos` and no typed label. `present.test.ts` failed red (`Speaker 9` instead of `Bill Kollatos`). After `speakerText()` used the display name and the panel used the names map, the same click showed `Bill Kollatos · 29:54`, `Liam Le will try it independently` showed `Liam Le · 1:20:38`, and transcript `Play from 0:04` showed `Liam Le · 0:04`. Unnamed transcript lines stayed `Unnamed speaker`. Worker suite: 505 passed, 1 skipped. API: 107. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## Downloaded action lists name the settled person (2026-12-28)

**Decision.** The CSV and Excel action lists name a settled person the same way the brief does. A leftover `Spk_8` or `spk_8` in an action statement becomes that person's name. An unnamed voice still reads as `Speaker N`. The stored graph keeps the machine ids.

**Verified:** Live Kollab `actions.csv` contained `Spk_8 wants to see screens and manuals.` and `spk_8 wants Maddie to tell spk_8 what Maddie likes and dislikes.` `test_downloaded_action_lists_name_the_settled_person` failed red on that leftover id. After the export named those statements, the live MCP download printed `Bill Kollatos wants to see screens and manuals.` and `Bill Kollatos wants Maddie to tell Bill Kollatos what Maddie likes and dislikes.`, with no leftover `spk_` ids in the CSV or Excel sheet. The portal Downloads page reported both files downloaded. Overview still named Bill Kollatos and Liam Le, and `No owner named` stayed on the several-speaker actions. Worker suite: 505 passed, 1 skipped. API: 108. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## Public analysis findings name the settled person (2026-12-28)

**Decision.** `GET /v1/jobs/{id}/analysis` names a settled person in finding text. An unnamed voice, or a voice whose meeting is already gone, reads as `Speaker N`. The stored MCP graph keeps the machine ids. A later change names assignee, asked-by, and decided-by on the same analysis.

**Verified:** Live `GET /v1/jobs/ae68b43ca0166675334cc7c9/analysis` returned `Spk_0 says improving the lookup is next and that they are still working on the improvement.` and `spk_0 prefers working on a real scenario.` That meeting had already been deleted, so the cached result was the only remaining copy. `test_public_analysis_findings_name_the_settled_person` failed red on `Spk_8 says they will send the item out.` `test_cached_public_analysis_does_not_keep_a_voice_id_after_the_meeting_is_gone` failed red on the cached `Spk_0` sentence. After naming, the live GET printed `Speaker 1 says improving the lookup is next...` and `Speaker 1 prefers working on a real scenario.`, with 0 leftover `spk_` ids in finding text. Stored Kollab `project_result` findings named `Bill Kollatos says they will send the item out.` with 0 leftover ids. Worker suite: 505 passed, 1 skipped. API: 110. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## Public analysis names who decided, owned, and asked (2026-12-28)

**Decision.** `GET /v1/jobs/{id}/analysis` names a settled person on `decided_by`, `assignee`, and `asked_by`. An unnamed voice, or a voice whose meeting is already gone, reads as `Speaker N`. The graph still maps `speaker_hypothesis_id` to a name. The MCP digest still keeps assignee as a voice id.

**Verified:** Live `GET /v1/jobs/ae68b43ca0166675334cc7c9/analysis` returned `decided_by: spk_4`, `assignee: spk_2`, and `asked_by: spk_4`. Graph GET for that deleted meeting was 404. `test_public_analysis_names_the_settled_person_on_owner_fields` failed red on `decided_by == spk_8`. After naming, the live GET printed `Speaker 5` and `Speaker 1` on those fields, with 0 leftover ids. Stored Kollab `project_result` named action owners `Liam Le` and `Bill Kollatos`, and questions `asked_by` `Bill Kollatos`. Worker suite: 505 passed, 1 skipped. API: 111. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A finished job whose meeting is gone says the graph is gone (2026-12-28)

**Decision.** `GET /v1/jobs/{id}/graph` on a finished job whose meeting row is gone answers 404 with `The graph is no longer on this server.` An unknown job id still answers `Job not found.` The cached analysis and transcript stay readable.

**Verified:** Live `GET /v1/jobs/ae68b43ca0166675334cc7c9` and `/analysis` returned 200, while `/graph` returned 404 `Job not found.`, the same sentence as an unknown job id. `test_graph_of_a_finished_job_says_the_graph_is_gone_when_the_meeting_is_gone` failed red on that sentence. After the change, the live graph GET printed `The graph is no longer on this server.`, the job and analysis stayed 200, and an unknown job id still printed `Job not found.` Worker suite: 505 passed, 1 skipped. API: 112. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A brief with no digest names the settled person (2026-12-28)

**Decision.** When `brief.html` or `brief.pdf` has no digest, the download names a settled person in synthesis sentences, action statements, and omission reasons. An unnamed voice reads as `Speaker N`. The stored graph keeps the machine ids. A meeting that already has a digest still uses the digest brief.

**Verified:** Stored Kollab projected with `digest` removed rendered `brief.html` and `brief.pdf` with 13 leftover ids, sample `Spk_4 wants a list of questions and wants to send them.` `test_a_brief_without_a_digest_names_the_settled_person` failed red on that unnamed sentence. After naming, the same no-digest projection printed `Liam Le wants a list of questions and wants to send them.`, with 0 leftover ids in HTML and PDF. Live Kollab, which has a digest, still downloaded a brief with 0 leftover ids and named Bill Kollatos and Liam Le. The portal Downloads page reported `Brief (web page) downloaded`. Overview still named Bill Kollatos, Liam Le, and Ly Ho, and `No owner named` stayed on the several-speaker actions. Worker suite: 505 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A cached quality result still honours cancel (2026-12-28)

**Decision.** A quality run attaches the cancel flag before it looks up a cached walkaway. If the meeting is already stopped, the run raises `AnalysisCancelled` instead of returning the cache. Identity fusion after that cache hit can still see the stop.

**Verified:** A cache hit printed `should_stop_attached False`. `test_a_cached_quality_result_still_honours_cancel` failed red on that unset flag. After the change, the same cache hit attached the flag, and a cancelled cache hit raised `AnalysisCancelled`. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 506 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## Cached ingest stages still honour cancel (2026-12-28)

**Decision.** A cancelled meeting stops before Sonic replays a saved segment, and before a cached Pegasus scan, diarization, frame reading, or context conversion is returned. Prepare that finishes after cancel also stops before those stages start.

**Verified:** A cancelled Sonic cache replay finished with 3 spans and opened 0 sessions. Assemble after PCM cancel still returned cached diarization, Pegasus, and frames. `test_a_cached_sonic_replay_still_honours_cancel` and `test_a_cached_ingest_stage_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same cancelled Sonic replay raised, and each cached ingest stage raised. `test_a_cached_context_conversion_still_honours_cancel` covers the sibling context cache. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. After restart, Overview still named Bill Kollatos, Liam Le, and Ly Ho, leftover `spk_` ids were 0, and the video readyState was 4. Worker suite: 511 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A cancelled reindex still honours cached and fresh turns (2026-12-28)

**Decision.** A reindex that recovers speaker turns stops when the meeting is cancelled, including after a cached diarization hit and after a fresh diarization finishes.

**Verified:** Cancel after PCM still returned cached turns `[(0, 1000, 'spk_0')]`. Cancel after a fresh diarization also returned those turns. `test_a_cached_reindex_turn_lookup_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, both the cache lookup and the fresh diarization raised. Live Kollab was not reindexed, because the Bedrock budget cap is still an owner decision. Worker suite: 513 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A cancelled transcript ingest does not write source or names (2026-12-28)

**Decision.** If a transcript meeting is cancelled after the file is read, the worker does not write the finished source block or the names from the file. Analysis also stops before identity and quality.

**Verified:** Cancel after transcript assemble still wrote `source.kind transcript` and `speaker_names` `Maya Chen` onto the cancelled row. `test_a_cancelled_transcript_ingest_does_not_write_source_or_names` failed red because `AnalysisCancelled` was not raised. After the change, the same cancel raised, source stayed pending, and no names were stored. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 514 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A cancelled context load does not mark documents ready (2026-12-28)

**Decision.** If a meeting is cancelled after the reference files finish loading, the worker does not write those files as ready. A load that fails after cancel also leaves the pending items alone.

**Verified:** Cancel after `load_library` still wrote context item status `ready` onto the cancelled row and returned the library. A failed load after cancel wrote `failed`. `test_a_cancelled_context_load_does_not_mark_documents_ready` failed red because `AnalysisCancelled` was not raised. `test_a_cancelled_context_load_does_not_mark_documents_unread` failed red because the item became `failed`. After the change, the ready path raised and left the item pending, and the unread path left the item pending. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 516 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## Assemble still honours cancel after the parallel ingest stages (2026-12-28)

**Decision.** After Sonic, diarization, and the picture stages finish, assemble stops if the meeting is already cancelled. It does not clamp times or attach speakers on a stopped meeting.

**Verified:** Cancel at the end of Sonic still returned a ledger with turns `[(0, 1000, 'spk_0')]`. `test_assemble_still_honours_cancel_after_parallel_stages` failed red because `AnalysisCancelled` was not raised. After the change, the same cancel raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 517 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A quality cache lookup still honours cancel (2026-12-28)

**Decision.** After a quality cache lookup, the run stops if the meeting is already cancelled. It does not return the cached walkaway.

**Verified:** A cache lookup that set the stop flag still returned `{'cached': True}`. `test_a_quality_cache_lookup_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same lookup raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 518 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A Sonic cache lookup still honours cancel (2026-12-28)

**Decision.** After a Sonic transcript cache lookup, transcription stops if the meeting is already cancelled. It does not rebuild the saved lines.

**Verified:** A cache lookup that set the stop flag still printed `sonic sonic-0: replayed 1 saved lines`. `test_a_sonic_cache_lookup_still_honours_cancel` first passed because the next segment still raised; the test was tightened to assert that `_replay` was not called, then failed red on one replay. After the change, the lookup raised and `_replay` was not called. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 519 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A context cache read still honours cancel (2026-12-28)

**Decision.** After a cached or fresh context conversion is read, the loader stops if the meeting is already cancelled. It does not accept that document.

**Verified:** A cache read that set the stop flag still returned 1 ready document. `test_a_context_cache_read_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same read raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 520 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A plain file read still honours cancel (2026-12-28)

**Decision.** After a plain transcript or context file is read, the worker stops if the meeting is already cancelled. It does not parse or return that text.

**Verified:** A plain context read that set the stop flag still returned the converted notes. A plain transcript read that set the stop flag still returned a finished Transcript. `test_a_plain_context_read_still_honours_cancel` and `test_a_plain_transcript_read_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, both reads raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 522 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A transcript parse still honours cancel (2026-12-28)

**Decision.** After a transcript file is parsed, the worker stops if the meeting is already cancelled. It does not return the finished lines.

**Verified:** Cancel during `parse_text` still returned a Transcript with 2 utterances. `test_a_transcript_parse_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same parse raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 523 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## Transcript assemble still honours cancel after the spans are built (2026-12-28)

**Decision.** After a transcript ledger is built, assemble stops if the meeting is already cancelled. It does not return that ledger.

**Verified:** Cancel during ledger construction still returned a ledger with 2 spans. `test_assemble_transcript_still_honours_cancel_after_spans` failed red because `AnalysisCancelled` was not raised. After the change, the same cancel raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 524 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A cancelled context conversion does not write the cache (2026-12-28)

**Decision.** If a meeting is cancelled after a reference file is converted, the worker does not write that conversion into the cache.

**Verified:** Cancel after `to_markdown` still wrote the conversion cache file. `test_a_cancelled_context_conversion_does_not_write_the_cache` failed red because the cache file existed after `AnalysisCancelled`. After the change, the same cancel raised and left no cache file. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 525 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A cancelled ingest stage does not write the artifact cache (2026-12-28)

**Decision.** If a meeting is cancelled after diarization, the picture scan, or the frame scan finishes, the worker does not write that stage into the artifact cache.

**Verified:** Cancel after live diarization still wrote the diarization cache. `test_a_cancelled_ingest_stage_does_not_write_the_cache` failed red on diarization, Pegasus, and frames because the cache file existed after `AnalysisCancelled`. After the change, each cancel raised and left no cache file. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 528 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A cancelled Sonic segment does not write the transcript cache (2026-12-28)

**Decision.** If a meeting is cancelled after a Sonic segment finishes, the worker does not write that segment into the transcript cache.

**Verified:** Cancel after the first Sonic segment still wrote cache key `sonic-0`. `test_a_cancelled_sonic_segment_does_not_write_the_cache` failed red because the cache file existed after `AnalysisCancelled`. After the change, the same cancel raised and left no cache file. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 529 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A cancelled meeting row does not wait out the rest of the runner pause (2026-12-28)

**Decision.** While the worker waits for a stored meeting, it returns as soon as that row appears, including a cancelled row. It does not sleep out the rest of the pause.

**Verified:** A cancelled row that appeared 0.15s into a 1.0s pause still made `wait_for_meeting` return after 1.005s. `test_wait_for_meeting_returns_when_a_cancelled_row_appears_during_the_pause` failed red because the wait took 1.001s. After the change, the same wait returned in 0.204s. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 530 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A remote cancelled meeting row is synced before the runner pause (2026-12-28)

**Decision.** While the worker waits for a stored meeting, it syncs the remote row before and during the pause. It does not sleep out the pause before looking at a meeting that is already stored elsewhere.

**Verified:** A cancelled row already stored remotely still made `wait_for_meeting` return after 1.063s with a 1.0s pause. `test_wait_for_meeting_syncs_a_remote_cancelled_row_without_waiting_out_the_pause` failed red because the wait took about 1.1s. After the change, the same wait returned immediately. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 531 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A cancelled diarizer does not wait out the one-second poll (2026-12-28)

**Decision.** If a meeting is cancelled while the diarizer is running, the worker stops that process without waiting out the one-second poll.

**Verified:** Cancel already set before the diarizer wait still took 1.007s to raise `AnalysisCancelled`. `test_a_cancelled_diarizer_does_not_wait_out_the_poll` failed red because the wait took about 1.0s. After the change, the same cancel raised in 0.009s. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 532 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A diarizer read still honours cancel (2026-12-28)

**Decision.** After the diarizer turns file is read, the worker stops if the meeting is already cancelled. It does not return those turns.

**Verified:** Cancel during the turns file read still returned one speaker turn. `test_a_diarizer_read_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same read raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 533 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## Frame merge still honours cancel (2026-12-28)

**Decision.** While cached or live frame readings are merged into screens, the worker stops if the meeting is already cancelled. It does not return those screens.

**Verified:** `merge_readings` had no stop flag and still returned 1 screen. `test_merge_readings_still_honours_cancel` failed red because `should_stop` was not accepted. After the change, the same merge raised `AnalysisCancelled`. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 534 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A frame scan still honours cancel (2026-12-28)

**Decision.** After the last sampled frame is read, the worker stops if the meeting is already cancelled. It does not return those readings.

**Verified:** A one-frame scan with cancel set after the vision call still returned 1 reading. `test_a_frame_scan_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same scan raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 535 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A probe read still honours cancel (2026-12-28)

**Decision.** After ffprobe output is parsed, the worker stops if the meeting is already cancelled. It does not return that probe result.

**Verified:** Cancel after a patched ffprobe still returned a streams dict. `test_a_probe_read_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same probe raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 536 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A duration scan still honours cancel (2026-12-28)

**Decision.** After packet times are scanned, the worker stops if the meeting is already cancelled. It does not return that duration.

**Verified:** Cancel after a patched packet scan still returned 1000 ms. `test_a_duration_scan_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same scan raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 537 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A PCM read still honours cancel (2026-12-28)

**Decision.** After the PCM file is read back, the worker stops if the meeting is already cancelled. It does not return that sample count.

**Verified:** Cancel after a patched PCM extract still returned 8 samples. `test_a_pcm_read_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same read raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 538 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A frame extract still honours cancel (2026-12-28)

**Decision.** After a sampled jpeg is written, the worker stops if the meeting is already cancelled. It does not return that frame path.

**Verified:** Cancel after a patched frame extract still returned the jpeg path. `test_a_frame_extract_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same extract raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 539 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A silence scan still honours cancel (2026-12-28)

**Decision.** After silence ranges are parsed, the worker stops if the meeting is already cancelled. It does not return those ranges.

**Verified:** Cancel after a patched silencedetect still returned one silence range. `test_a_silence_scan_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same scan raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 540 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A download read still honours cancel (2026-12-28)

**Decision.** After a stored object is copied, the worker stops if the meeting is already cancelled. It does not return that path, and it removes the copied file.

**Verified:** Cancel after the last download chunk still returned the copied file. `test_a_download_read_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same download raised and left no copied file. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 541 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A window cut still honours cancel (2026-12-28)

**Decision.** After a Pegasus window is cut, the worker stops if the meeting is already cancelled. It does not return that window, and it removes the cut file.

**Verified:** Cancel after a patched ffmpeg still returned the cut path. `test_a_window_cut_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same cut raised and left no window file. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 542 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## An upload still honours cancel (2026-12-28)

**Decision.** After a window is uploaded, the worker stops if the meeting is already cancelled. It does not return that object URI.

**Verified:** Cancel after a patched upload still returned the s3 URI. `test_an_upload_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same upload raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 543 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A Pegasus window still honours cancel (2026-12-28)

**Decision.** After a Pegasus window is classified, the worker stops if the meeting is already cancelled. It does not return those observations.

**Verified:** A one-window analyze with cancel set after the invoke still returned 1 observation. `test_a_pegasus_window_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same analyze raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 544 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## Assemble still honours cancel after PCM is read (2026-12-28)

**Decision.** After assemble reads the PCM file back, the worker stops if the meeting is already cancelled. It does not report transcription progress.

**Verified:** Cancel after `audio.pcm` was read still reported “Streaming audio transcription”. `test_assemble_still_honours_cancel_after_pcm_read` failed red because that progress line was still sent. After the change, the same assemble raised and sent no progress. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 545 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A frame jpeg read still honours cancel (2026-12-28)

**Decision.** After a sampled jpeg is read, the worker stops if the meeting is already cancelled. It does not start the vision call.

**Verified:** Cancel after the jpeg was read still called the vision model once. `test_a_frame_jpeg_read_still_honours_cancel` failed red because that call still ran. After the change, the same scan raised and made no vision call. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 546 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A reasoner turn still honours cancel (2026-12-28)

**Decision.** After a reasoner turn is validated, the worker stops if the meeting is already cancelled. It does not return that turn.

**Verified:** Cancel after the transport responded still returned `{'label': 'entails'}`. `test_a_reasoner_turn_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same turn raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 547 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A Sonic segment still honours cancel (2026-12-28)

**Decision.** After the last Sonic segment is transcribed, the worker stops if the meeting is already cancelled. It does not return those spans.

**Verified:** A one-segment transcribe with cancel set after `_attempt` still returned 1 span. `test_a_sonic_segment_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same transcribe raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 548 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A chunk transcript still honours cancel (2026-12-28)

**Decision.** After the last Fish or ElevenLabs chunk is transcribed, the worker stops if the meeting is already cancelled. It does not return those spans.

**Verified:** Cancel after the last chunk post still returned 1 span. `test_a_chunk_transcript_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same transcription raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 549 passed, 1 skipped. API: 113. Jev: 26. Contracts: 11. Portal: 149. Typecheck clean.

## A Jev response still honours cancel (2026-12-28)

**Decision.** After a Jev response is parsed, the worker stops if the meeting is already cancelled. It does not return that object.

**Verified:** Cancel after the transport returned 200 still returned `{'ok': True}`. `test_a_jev_response_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same evaluate raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 549 passed, 1 skipped. API: 113. Jev: 27. Contracts: 11. Portal: 149. Typecheck clean.

## A model reply still honours cancel (2026-12-28)

**Decision.** After a Groq, OpenRouter, NIM, or Bedrock reply is parsed, the worker stops if the meeting is already cancelled. It does not return that reply.

**Verified:** Cancel after each opener returned 200 still returned the parsed reply. `test_a_chat_reply_still_honours_cancel`, `test_a_nim_reply_still_honours_cancel`, and `test_a_bedrock_reply_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same calls raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 552 passed, 1 skipped. API: 113. Jev: 27. Contracts: 11. Portal: 149. Typecheck clean.

## A classified media file still honours cancel (2026-12-28)

**Decision.** After a media file is classified, the worker stops if the meeting is already cancelled. It does not return that kind.

**Verified:** Cancel after `probe` returned still returned `"video"` for `src/meeting.mp4`. `test_a_classified_file_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same classify raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 553 passed, 1 skipped. API: 113. Jev: 27. Contracts: 11. Portal: 149. Typecheck clean.

## A loaded context library still honours cancel (2026-12-28)

**Decision.** After the last context item is loaded, the worker stops if the meeting is already cancelled. It does not return that library.

**Verified:** Cancel after the last document gist still returned a ready item. `test_a_loaded_context_library_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same load raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 554 passed, 1 skipped. API: 113. Jev: 27. Contracts: 11. Portal: 149. Typecheck clean.

## A ranked walkaway still honours cancel (2026-12-28)

**Decision.** After a walkaway is ranked, the worker stops if the meeting is already cancelled. It does not return that digest.

**Verified:** Cancel after the Jev client returned scores still returned the ranked decisions. `test_a_ranked_walkaway_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same rank raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 554 passed, 1 skipped. API: 113. Jev: 28. Contracts: 11. Portal: 149. Typecheck clean.

## A sorted review queue still honours cancel (2026-12-28)

**Decision.** After a review queue is sorted, the worker stops if the meeting is already cancelled. It does not return that order.

**Verified:** Cancel after the Jev client returned scores still returned `['a', 'b']`. `test_a_sorted_review_queue_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same sort raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 554 passed, 1 skipped. API: 113. Jev: 29. Contracts: 11. Portal: 149. Typecheck clean.

## An ordered walkaway section still honours cancel (2026-12-28)

**Decision.** After a walkaway section is ordered, the worker stops if the meeting is already cancelled. It does not return those rows.

**Verified:** Cancel after the Jev client returned scores still returned the ordered section. `test_an_ordered_walkaway_section_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same order raised. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 554 passed, 1 skipped. API: 113. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## A quality model call still honours cancel (2026-12-28)

**Decision.** After a quality model call returns, the worker stops if the meeting is already cancelled. It does not apply that turn.

**Verified:** Cancel after the compaction call returned still applied the omit list. `test_a_quality_call_still_honours_cancel` failed red because compaction still ran. After the change, the same run raised and applied nothing. Live Kollab was not re-analysed, because the Bedrock budget cap is still an owner decision. Worker suite: 555 passed, 1 skipped. API: 113. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## A lens model call still honours cancel (2026-12-29)

**Decision.** After a lens model call returns, the worker stops if the meeting is already cancelled. It does not keep that lens answer.

**Verified:** Cancel after the lens call returned still kept `none_in_transcript`. `test_a_lens_call_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same call raised. Live Kollab was not re-analysed. Local defaults are now NVIDIA NIM for text and Fish Audio for speech, so a later analysis does not spend AWS credit. A NIM video meeting reads frames on NIM Super VL and skips the Bedrock Pegasus scan. Worker suite: 558 passed, 1 skipped. API: 113. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## Live Pegasus scans are not started (2026-12-29)

**Decision.** A video meeting does not start a TwelveLabs Pegasus scan. A saved scan can still be restored. Frames still read the picture.

**Verified:** A Bedrock video assemble used to construct `PegasusClient`. `test_a_video_meeting_does_not_call_pegasus` failed red because that client was still built. After the change, the same assemble skipped the scan and kept the frame path. Worker suite: 558 passed, 1 skipped.

## An artifact cache read still honours cancel (2026-12-29)

**Decision.** After an artifact cache file is read, the worker stops if the meeting is already cancelled. It does not return the saved diarization, scan, or frames.

**Verified:** Cancel after the cache file was read still returned the saved turns. `test_an_artifact_cache_read_still_honours_cancel` failed red because `get()` did not accept `should_stop`. After the change, the same read raised `AnalysisCancelled`. Live Kollab was not re-analysed. Local analysis stays on NVIDIA NIM and Fish Audio, and a live Pegasus scan is not started. Worker suite: 559 passed, 1 skipped. API: 113. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## A parallel pool still honours cancel (2026-12-29)

**Decision.** After the last item in a parallel pool finishes, the worker stops if the meeting is already cancelled. It does not return those results.

**Verified:** Cancel after the last pool item finished still returned `[1, 2]`. `test_map_ordered_still_honours_cancel` failed red because `map_ordered` did not accept `should_stop`. After the change, the same pool raised `AnalysisCancelled`. Live Kollab was not re-analysed. Local analysis stays on NVIDIA NIM and Fish Audio. Worker suite: 560 passed, 1 skipped. API: 113. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## AWS Bedrock and Sonic are not offered (2026-12-29)

**Decision.** The default text family is NVIDIA NIM and the default transcription service is Fish Audio. Bedrock and Sonic are marked unavailable. Submit refuses them. Assemble refuses Sonic instead of constructing `SonicClient`.

**Verified:** A submit with no provider recorded `bedrock`, and Settings listed Bedrock and Sonic as available. `test_default_provider_is_nim_and_is_recorded`, `test_bedrock_and_sonic_are_refused`, and `test_assemble_does_not_call_sonic` failed red for those reasons. After the change, a default submit records NIM and Fish, Bedrock and Sonic are refused, and assemble raises `sonic-unavailable` without constructing `SonicClient`. Live Kollab was not re-analysed. Worker suite: 562 passed, 1 skipped. API: 113. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## Coverage still honours cancel after the auditor returns (2026-12-29)

**Decision.** After the coverage auditor returns, the worker stops if the meeting is already cancelled. It does not start the supplement call.

**Verified:** Cancel after the coverage auditor returned still started `meeting.supplement.v1`. `test_coverage_still_honours_cancel` failed red because the supplement call ran. After the change, the same coverage stage raised `AnalysisCancelled` and called only `meeting.coverage.v1`. Live Kollab was not re-analysed. Local analysis stays on NVIDIA NIM and Fish Audio, and a live Pegasus scan is not started. Worker suite: 573 passed, 1 skipped. API: 113. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## Decision status still honours cancel (2026-12-29)

**Decision.** After the lenses return, the worker stops if the meeting is already cancelled. It does not write decision status onto the claims.

**Verified:** Cancel during decision-status apply still wrote `aligned` onto the claim. `test_decision_status_still_honours_cancel` failed red because `_apply_decisions` did not accept `should_stop`. After the change, the same apply raised `AnalysisCancelled` and left the claim unchanged. Live Kollab was not re-analysed. Local analysis stays on NVIDIA NIM and Fish Audio. Worker suite: 574 passed, 1 skipped. API: 113. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## Lens merge still honours cancel (2026-12-29)

**Decision.** After the lens pool returns, the worker stops if the meeting is already cancelled. It does not merge those turns into findings.

**Verified:** Cancel while lens turns were merged still returned 1 finding. `test_lens_merge_still_honours_cancel` failed red because `AnalysisCancelled` was not raised. After the change, the same merge raised. Live Kollab was not re-analysed. Local analysis stays on NVIDIA NIM and Fish Audio. Worker suite: 575 passed, 1 skipped. API: 113. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## Digest grounding still honours cancel (2026-12-29)

**Decision.** After the digest turn is grounded, the worker stops if the meeting is already cancelled. It does not start the digest review call.

**Verified:** Cancel after the digest turn was grounded still started `meeting.digest_review.v1`. `test_digest_still_honours_cancel_after_grounding` failed red because the review call ran. After the change, the same digest stage raised `AnalysisCancelled` and called only `meeting.digest.v1`. Live Kollab was not re-analysed. Local analysis stays on NVIDIA NIM and Fish Audio. Worker suite: 576 passed, 1 skipped. API: 113. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## Visual lenses cannot claim nothing shown when screens exist (2026-12-29)

**Decision.** When screens were read, or the visual scan was skipped, `cross_modal` and `documentary` cannot stay `none_in_transcript`. They are `not_evaluated` unless a finding already exists.

**Verified:** A stored Kollab graph with screens still published those dimensions as `none_in_transcript`. `test_visual_lenses_cannot_claim_nothing_shown_when_screens_exist` and `test_visual_dimensions_are_not_absent_when_screens_exist` failed red on that value. After the change, both dimensions read `not_evaluated`. Live Kollab `read_graph` listed 77 screens and the same honest dimensions. Worker suite: 577 passed, 1 skipped. API: 114. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## Leftover speech is listed as a coverage gap (2026-12-29)

**Decision.** A speech span with no claim, omission, or stored gap is published as a coverage gap. The reason is `This part of the recording was not checked.`

**Verified:** Stored Kollab omitted span `vMXMY-fqe2sxPGzO-sonic-7-833` at 47:16. `test_uncovered_speech_is_listed_as_a_gap` failed red because leftover gaps were `[]`. After the change, the published graph listed that span. Live Evidence showed `304 parts not checked`. API: 115 passed.

## Confirmed figures appear when the digest omitted them (2026-12-29)

**Decision.** After stored or grounded key figures are kept, a confirmed or likely figure claim whose span is not already listed is added to the walkaway. The citation quote is the value and the claim text is what it measures.

**Verified:** Live Kollab Overview had no figures, while Evidence already listed confirmed counts such as nine of ten interviews and ninety percent of the work. Stored and projected `key_figures` were both `[]`. `test_confirmed_figure_claims_appear_when_the_digest_omitted_them` and `test_a_confirmed_figure_claim_is_kept_when_the_digest_omitted_it` failed red on those empty lists. After the change, the projected Kollab digest listed 6 figures. Live Overview walkthrough showed those 6 figure rows, named Liam Le and Bill Kollatos, leftover `spk_` ids 0, and video readyState 4. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 578 passed, 1 skipped. API: 116. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## Topic headers count figures (2026-12-29)

**Decision.** A walkthrough topic header counts the figures that land in that topic, the same way it already counts screens, answers, actions, and ideas.

**Verified:** Live Kollab headers omitted figures. The 44:55 topic held five figure rows and read `9 screens · 1 idea`. The storyline test expected counts without a figures tally. After the change, that test requires `figures: 1`. Live headers read `9 screens · 1 idea · 5 figures` and `9 screens · 3 actions · 1 figure`. Video readyState 4. Portal: 149. Typecheck clean.

## Walkaway figures stay confirmed and settled (2026-12-29)

**Decision.** The walkaway fill lists only a confirmed figure claim, and it skips a claim whose text offers alternative quantities. Likely example counts and a variant range stay on Evidence.

**Verified:** Live Kollab Overview listed six figure rows, including `One job might involve one question or fifty questions` and a likely example about three of ten inputs. `test_a_variant_figure_claim_is_not_listed_on_the_walkaway`, `test_a_likely_figure_claim_is_not_listed_on_the_walkaway`, and the matching worker tests failed red because those claims were filled. After the change, the projected digest listed two figures: nine of ten interviews, and ninety percent of the work. Live Overview showed those two rows, topic headers `1 figure` at 44:55 and 1:03:42, leftover `spk_` ids 0, and video readyState 4. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 580 passed, 1 skipped. API: 118. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## Summary names confirmed walkaway figures (2026-12-29)

**Decision.** After key figures are kept, the summary gains one sentence built from figure labels whose value and label are absent from the summary. The sentence cites those figure spans. A likely example count and a variant range stay off that sentence.

**Verified:** Live Kollab Overview summary had four sentences and named neither nine of ten interviews nor ninety percent of the work. `test_confirmed_figures_are_named_in_the_summary_when_the_digest_omitted_them` and `test_a_confirmed_figure_is_named_in_the_summary_when_the_digest_omitted_it` failed red because the summary stayed unchanged. After the change, the projected summary listed five sentences, the last naming both confirmed figures. Live Overview showed `Bill Kollatos received nine responses from ten interviews. The system completes ninety percent of the work being discussed.` with play from 53:35. Variant and likely example figures stayed off the summary. Leftover `spk_` ids 0. Video readyState 4 duration 4863.6875. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 119. Jev: 30. Contracts: 11. Portal: 149. Typecheck clean.

## Insights Length matches the meeting header (2026-12-29)

**Decision.** Insights Length uses the last span end, the same clock as the meeting header. The footer still names transcribed speech from the last speech end.

**Verified:** Live Kollab header read `1 h 21 min` while Insights Length read `1 h 20 min`, and the footer called the recording length transcribed speech. `length uses the recording end, including trailing silence` failed red with `1 h 20 min`. After the change, live Insights Length read `1 h 21 min` and `78% spoken`, and the footer read `1 h 20 min of transcribed speech`. Video readyState 4 duration 4863.6875. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 119. Jev: 30. Contracts: 11. Portal: 150. Typecheck clean.

## Overview talk shares count overlapping lines once (2026-12-29)

**Decision.** Overview talk share counts overlapping lines of one voice once, the same union Insights already uses.

**Verified:** Live Kollab Overview read Bill Kollatos 51% and Liam Le 49%, while Insights read 52% and 48%. `talkTime counts overlapping lines of one voice once` failed red with share `0.68` against `0.6`. After the change, Overview and Insights both read Bill Kollatos 52%, Liam Le 48%, and Ly Ho 0.3%. Video readyState 4. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 119. Jev: 30. Contracts: 11. Portal: 151. Typecheck clean.

## Insights topic length matches the Overview (2026-12-29)

**Decision.** Insights topic bars show chapter length, matching Overview. Topic mix counts overlapping lines of one voice once, so a speaker cannot read longer than the topic.

**Verified:** Live Kollab Overview first topic read `5 min 9 s`, while Insights read `7 min 49 s` and Liam Le `6 min 46 s`. `topic mix counts overlapping lines of one voice once` failed red with `13000` against `9000`. After the change, Insights topic lengths read `5 min 9 s`, `5 min 32 s`, `8 min 39 s`, `10 min`, `14 min`, `18 min`, `8 min 19 s`, and `8 min 52 s`, matching Overview. First topic split read Bill Kollatos `46 s` and Liam Le `3 min 42 s`. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 119. Jev: 30. Contracts: 11. Portal: 152. Typecheck clean.

## Insights stretch talk time stays inside the stretch (2026-12-29)

**Decision.** Insights stretch talk time unions overlapping speech, so a two-minute stretch cannot read longer than two minutes. Each voice is unioned separately.

**Verified:** Live Kollab Insights table read `2 min 59 s` at `0:00` and `4 min 35 s` at `42:00`. `stretch talk time counts overlapping speech once` failed red with `120000` against `60000`. After the change, all 41 stretches read at most `1 min 54 s`. `0:00` reads `1 min 39 s` and `42:00` reads `1 min 51 s`. Video readyState 4. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 119. Jev: 30. Contracts: 11. Portal: 153. Typecheck clean.

## Insights names unnamed speech on stretch and topic charts (2026-12-29)

**Decision.** Insights stretch and topic charts keep unnamed speech under an empty voice id and label it Unnamed speaker. Speaker count stays 3. Those lines are not given a guessed name.

**Verified:** Live Kollab Insights table read `58:00 | 1 min 28 s | —` and `1:00:00 | 1 min 38 s | —`. `stretch talk time keeps unnamed speech` failed red with `undefined` against `40000`. `topic mix keeps unnamed speech` failed red with `undefined` against `4000`. After the change, those rows read `Unnamed speaker`, and the topic at `44:55` reads Unnamed speaker `5 min 24 s`. Speakers stayed 3. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 119. Jev: 30. Contracts: 11. Portal: 155. Typecheck clean.

## Insights busy-chart legend names unnamed speech (2026-12-29)

**Decision.** The Insights busy-chart legend names Unnamed speaker when unnamed speech is drawn. Who carried the conversation still lists the three named people. Speaker count stays 3.

**Verified:** Live Kollab Insights When it was busy legend listed Bill Kollatos, Liam Le, and Ly Ho only. `busy chart legend names unnamed speech` failed red with `['Priya']` against `['Priya', 'Unnamed speaker']`. After the change, the live legend reads Bill Kollatos, Liam Le, Ly Ho, and Unnamed speaker. Who carried the conversation still lists the three named people. Speakers stayed 3. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 119. Jev: 30. Contracts: 11. Portal: 156. Typecheck clean.

## Insights Who answered whom keeps unnamed speech (2026-12-29)

**Decision.** Who answered whom keeps unnamed speech as Unnamed speaker. A named-to-named handoff is not counted across an unnamed line. Speaker count stays 3.

**Verified:** Live Kollab Who answered whom was a 3 by 3 matrix of Bill Kollatos, Liam Le, and Ly Ho, with Bill and Liam answering each other 82 times. Stored speech had 148 unnamed lines and two invented named-to-named handoffs across unnamed speech, including 53:37 Bill then unnamed then Liam. `hand-offs keep unnamed speech` failed red with `[['spk_0', 'spk_1', 1]]` against the unnamed turns. After the change, the live matrix includes Unnamed speaker. Bill and Liam answer each other 81 times. Bill follows unnamed speech 11 times and Liam 6 times. Speakers stayed 3. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 119. Jev: 30. Contracts: 11. Portal: 157. Typecheck clean.

## Talk shares include unnamed speech (2026-12-29)

**Decision.** Overview Who spoke and Insights Who carried the conversation include unnamed speech as Unnamed speaker. Named shares use all speech as the total. Speaker count stays 3. Unnamed speech is not offered a rename.

**Verified:** Live Kollab Overview Who spoke read Bill Kollatos 52%, Liam Le 48%, and Ly Ho 0.3%, with no Unnamed speaker. Stored unnamed speech was 8.95% of spoken time. `talkTime keeps unnamed speech` failed red with share `1` against `0.6`. After the change, Overview and Insights both read Bill Kollatos 48%, Liam Le 43%, Unnamed speaker 8.7%, and Ly Ho 0.3%. Speakers stayed 3. Overview still offers rename only for the three named people. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 119. Jev: 30. Contracts: 11. Portal: 158. Typecheck clean.

## Insights footer names unnamed speech (2026-12-29)

**Decision.** The Insights footer names unnamed speech when the charts include it. Speaker count stays 3.

**Verified:** Live Kollab Insights footer read `Computed from 3 voices and 1 h 20 min of transcribed speech` while the charts named Unnamed speaker at 8.7%. `insights footer names unnamed speech` failed red because the footer omitted unnamed speech. After the change, the live footer reads `Computed from 3 voices, unnamed speech, and 1 h 20 min of transcribed speech`. Speakers stayed 3. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 119. Jev: 30. Contracts: 11. Portal: 159. Typecheck clean.

## Overview walkthrough names unevaluated visual lenses (2026-12-29)

**Decision.** The Overview walkthrough names unevaluated lenses as not analysed. Screens stay counted as shown. The note uses the portal titles Audio and video and Documents mentioned. It does not say those topics were never shown.

**Verified:** Live Kollab Overview walkthrough read `8 topics · 67 screens shown` and never said Not analysed. The projected graph marked `cross_modal` and `documentary` `not_evaluated` with 77 screens. `unevaluated visual lenses are named as not analysed` failed red with `undefined` against `Not analysed: Audio and video, Documents mentioned.` After the change, the live walkthrough reads `Not analysed: Audio and video, Documents mentioned.` and still reads `8 topics · 67 screens shown`. Speakers stayed 3. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 119. Jev: 30. Contracts: 11. Portal: 160. Typecheck clean.

## Insights names unevaluated visual lenses (2026-12-29)

**Decision.** Insights names unevaluated lenses with the same note as the Overview walkthrough. The voice footer stays about speech. The note does not say those topics were never shown.

**Verified:** Live Kollab Insights had no Not analysed after Overview started naming those lenses. After the change, Insights reads `Not analysed: Audio and video, Documents mentioned.` The footer still reads `Computed from 3 voices, unnamed speech, and 1 h 20 min of transcribed speech`. Speakers stayed 3. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 119. Jev: 30. Contracts: 11. Portal: 160. Typecheck clean.

## Digest brief of a meeting needing review carries the partial notice (2026-12-29)

**Decision.** A downloaded digest brief of a `needs_review` meeting carries the same Partial brief notice as a brief with no digest. A ready digest brief stays without that notice. The MCP brief resource stays withheld.

**Verified:** Live Kollab is `needs_review` and has a digest. The downloaded `brief.html` had no Partial brief notice. `test_a_digest_brief_of_a_meeting_needing_review_carries_the_partial_notice` failed red because `Partial brief` was absent from the digest HTML. After the change, the live brief reads `Partial brief. It only includes points that were confirmed against the recording. 299 other statements were left out because they could not be confirmed.` The PDF carries the same notice. No leftover `spk_` ids. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 120. Jev: 30. Contracts: 11. Portal: 160. Typecheck clean.

## Partial brief left-out tally matches Overview (2026-12-29)

**Decision.** The Partial brief notice counts statements Overview and Evidence leave out: claims whose confidence is neither confirmed nor likely. Likely statements stay used. The review-queue total stays on the MCP summary.

**Verified:** Live Kollab Overview read `224 others could not be checked and are left out`, and Evidence read `224 left out` with `75 likely`. The downloaded brief said `299 other statements were left out`. `test_a_partial_brief_counts_only_statements_the_overview_leaves_out` failed red because the digest brief said `2 other statements` when one likely claim and one unverified claim were in the review queue. After the change, the live brief reads `224 other statements were left out because they could not be confirmed.` The PDF carries 224 and not 299. Overview still reads 224 left out. Speakers stayed 3. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 121. Jev: 30. Contracts: 11. Portal: 160. Typecheck clean.

## Partial digest brief names likely points (2026-12-29)

**Decision.** A partial digest brief that includes likely items says it includes confirmed points and points marked likely. A digest with only confirmed items, and a brief with no digest, keep the confirmed-only sentence.

**Verified:** Live Kollab brief said `It only includes points that were confirmed against the recording` while the same page carried 13 `[likely]` marks. `test_a_partial_digest_brief_does_not_claim_only_confirmed_points_when_likely_items_are_included` failed red because that confirmed-only sentence was still on a digest brief with a likely summary row. After the change, the live brief reads `Partial brief. It includes confirmed points and points marked likely. 224 other statements were left out because they could not be confirmed.` The PDF carries the same lead. Speakers stayed 3. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 122. Jev: 30. Contracts: 11. Portal: 160. Typecheck clean.

## Digest brief names unevaluated visual lenses (2026-12-29)

**Decision.** A downloaded brief names unevaluated dimensions as not analysed, using the portal titles. A meeting with no unevaluated dimension stays silent. The note does not say those topics were never shown.

**Verified:** Live Kollab digest brief had no Not analysed while Overview and Insights already named Audio and video and Documents mentioned. The projected graph marked `cross_modal` and `documentary` `not_evaluated` with 77 screens. `test_a_digest_brief_names_unevaluated_visual_lenses_as_not_analysed` failed red because the digest HTML omitted `Not analysed: Audio and video, Documents mentioned.` After the change, the live brief reads that sentence. The PDF carries the same note. The brief does not say Not mentioned. Speakers stayed 3. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 123. Jev: 30. Contracts: 11. Portal: 160. Typecheck clean.

## Evidence names unevaluated visual lenses (2026-12-29)

**Decision.** Evidence names unevaluated lenses with the same note as Overview and Insights. The tally of confirmed, likely, and left-out statements stays. The note does not say those topics were never shown.

**Verified:** Live Kollab Evidence read `224 left out` and never said Not analysed. `evidence names unevaluated visual lenses as not analysed` failed red with `undefined` against `Not analysed: Audio and video, Documents mentioned.` After the change, live Evidence reads `Not analysed: Audio and video, Documents mentioned.` and still reads `224 left out`. Speakers stayed 3. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 123. Jev: 30. Contracts: 11. Portal: 161. Typecheck clean.

## Downloads names unevaluated visual lenses (2026-12-29)

**Decision.** Downloads names unevaluated lenses with the same note as Overview, Insights, and Evidence. The download buttons stay. The note does not say those topics were never shown.

**Verified:** Live Kollab Downloads read `Take the brief, actions, captions or the full data with you.` and never said Not analysed. `downloads names unevaluated visual lenses as not analysed` failed red with `undefined` against `Not analysed: Audio and video, Documents mentioned.` After the change, live Downloads reads `Not analysed: Audio and video, Documents mentioned.` Evidence still reads that sentence. Speakers stayed 3. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 123. Jev: 30. Contracts: 11. Portal: 162. Typecheck clean.

## Transcript lists stored screens (2026-12-29)

**Decision.** Transcript lists published screens when observation notes are missing. Each row uses the screen title or the first copied line, with the screen start time. Observation rows stay off the MCP graph page.

**Verified:** Live Kollab Transcript listed speech and never showed What was shown on screen. The stored meeting has 27 observations and 77 screens. The projected graph omits observations and joins 27 video lines into `raw_transcript.video`. `transcript lists stored screens when observation notes are missing` failed red with `[]` against a Friday screen note. After the change, live Transcript reads `What was shown on screen (77)` and lists screen titles. Speakers stayed 3. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 123. Jev: 30. Contracts: 11. Portal: 163. Typecheck clean.

## Transcript names unevaluated visual lenses (2026-12-29)

**Decision.** Transcript names unevaluated lenses with the same note as Overview, Insights, Evidence, and Downloads. The screen list stays. The note does not say those topics were never shown.

**Verified:** Live Kollab Transcript listed `What was shown on screen (77)` and never said Not analysed. `transcript names unevaluated visual lenses as not analysed` failed red with `undefined` against `Not analysed: Audio and video, Documents mentioned.` After the change, live Transcript reads that sentence and still lists 77 screens. Speakers stayed 3. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 581 passed, 1 skipped. API: 123. Jev: 30. Contracts: 11. Portal: 164. Typecheck clean.

## Docs name NIM and Fish as the unset defaults (2026-12-29)

**Decision.** Routing, README, local development, MCP, and the architecture stack name NVIDIA NIM and Fish Audio as the unset defaults. Bedrock and Sonic stay named as listed and not offered. A live Pegasus scan is not started.

**Verified:** `docs/model-routing.md` said unset = Bedrock and unset = Sonic. README said long recordings need AWS credentials and the pipeline transcribes with Sonic. Local development said the worker uses the AWS chain for Bedrock. MCP.md said the local worker uses AWS credentials for model calls. The architecture stack listed Amazon Bedrock as the model layer. `test_docs_name_nim_and_fish_as_the_unset_defaults` failed red because `unset = NIM` was absent. After the change, those docs name NIM and Fish. Settings remained NVIDIA NIM and Fish Audio; Bedrock and Sonic stayed disabled. Worker suite: 581 passed, 1 skipped. API: 124. Jev: 30. Contracts: 11. Portal: 164. Typecheck clean.

## Denied free-provider calls name the analysis key (2026-12-29)

**Decision.** A denied NIM, Fish, Groq, OpenRouter, or ElevenLabs call says the analysis key was refused and to check the key in Settings. Storage upload session expiry still says to sign in to AWS again. The old AWS sentence stays accepted by the portal so a stored failure still reads.

**Verified:** `NotInvocable http401`, `NIM HTTP 401`, and `Fish Audio HTTP 403` mapped to `Sign in to AWS again`. `test_a_denied_nim_or_fish_call_does_not_ask_to_sign_in_to_aws` failed red because the NIM denial still used that AWS sentence. After the change, those denials read `Check the key in Settings`. An S3 upload session expiry still reads `Sign in to AWS again`. Settings remained NVIDIA NIM and Fish Audio. Worker suite: 582 passed, 1 skipped. API: 124. Jev: 30. Contracts: 11. Portal: 164. Typecheck clean.

## Settings pins name the models in use (2026-12-29)

**Decision.** Settings names the transcription, picture, and reasoning models the selected family actually runs. Unused AWS environment pins are not shown. Fish is `transcribe-2-pro`. ElevenLabs is `scribe_v2`. Picture reading uses NIM Super VL, or OpenRouter Super VL when that family is selected. Groq text models stay Groq; frames still read on NIM Super VL.

**Verified:** Live Settings with NVIDIA NIM and Fish Audio checked listed Transcription model `amazon.nova-2-5-sonic`, Meeting analysis model `twelvelabs.pegasus-1-2-v1:0`, and Reasoning model `au.anthropic.claude-haiku-5-5`. `settings pins name Fish and NIM while those families are selected` failed red with `undefined` against `transcribe-2-pro`. After the change, live Settings reads `transcribe-2-pro` and `nvidia/nemotron-3.5-super-vl-120b-a12b`. Choosing ElevenLabs showed `scribe_v2`. Choosing Groq showed `openai/gpt-oss-20b` and `openai/gpt-oss-120b`, with the picture still on NIM Super VL. NVIDIA NIM and Fish Audio were restored. Worker suite: 582 passed, 1 skipped. API: 124. Jev: 30. Contracts: 11. Portal: 165. Typecheck clean.

## Architecture diagrams name NIM and Fish as the live model services (2026-12-29)

**Decision.** The master diagram names NVIDIA NIM, Groq, OpenRouter, Fish Audio, and ElevenLabs as the external model services. The worker pipeline transcribes with Fish or ElevenLabs and reads frames. Sonic and Pegasus are not drawn as live stages.

**Verified:** `01-master-system.mmd` named Bedrock Nova Sonic and Sol/Luna/Pegasus. `03-worker-pipeline.mmd` named SonicClient.transcribe and PegasusClient.analyze. `test_architecture_diagrams_name_nim_and_fish_as_the_live_model_services` failed red because `NVIDIA NIM` was absent from the master diagram. After the change, the master diagram names NVIDIA NIM and Fish Audio, and the pipeline names FishClient or ElevenClient and FrameReader. Worker suite: 582 passed, 1 skipped. API: 125. Jev: 30. Contracts: 11. Portal: 165. Typecheck clean.

## Execution traces name Fish and frames, not live Sonic or Pegasus (2026-12-29)

**Decision.** Trace T5 transcribes with Fish Audio or ElevenLabs, reads frames, and does not start a live Pegasus scan. Sonic is refused. A saved Pegasus scan can still be restored.

**Verified:** T5 said Video: parallel Sonic, Pegasus, diarize, frames, then `SonicClient.transcribe` and `PegasusClient.analyze`. `test_execution_traces_do_not_claim_live_sonic_or_pegasus_stages` failed red because `FishClient` and `Fish Audio` were absent. After the change, T5 names Fish Audio or ElevenLabs, FishClient or ElevenClient, and FrameReader, and says a live Pegasus scan is not started. Worker suite: 582 passed, 1 skipped. API: 126. Jev: 30. Contracts: 11. Portal: 165. Typecheck clean.

## README names NIM and Fish keys for a local run (2026-12-29)

**Decision.** A local run needs NVIDIA NIM and Fish Audio keys. Playback still needs MinIO or an AWS bucket. AWS CLI is named for presigned playback URLs. Layout names Fish or ElevenLabs transcription. Data handling names Fish, ElevenLabs, NIM, Groq, OpenRouter, and sampled frames. Troubleshooting names the analysis key. Staging CDK can still mention AWS infrastructure.

**Verified:** README Prerequisites said a local run needs AWS credentials with Amazon Bedrock access, layout said Sonic transcription, data handling listed Sonic, Bedrock, and Pegasus as live destinations, and troubleshooting mapped the old AWS sign-in sentence to expired Bedrock credentials. `test_readme_does_not_require_bedrock_credentials_for_a_local_run` failed red because that Bedrock credential sentence was still present. After the change, Prerequisites name `NVIDIA_NIM_API_KEY_1` and `FISH_AUDIO_API_KEY_1`. Live Settings remained NVIDIA NIM and Fish Audio. Worker suite: 582 passed, 1 skipped. API: 127. Jev: 30. Contracts: 11. Portal: 165. Typecheck clean.

## Local development names Settings model choice and the analysis key (2026-12-29)

**Decision.** Local development says Settings lets a person choose the text family, the transcription service, and the fast and long-reasoning models. Keys stay writable. The models in use are shown for reference. A refused key on a long recording says to check the key in Settings.

**Verified:** `docs/local-development.md` said Settings model and region values are fixed by the release and shown read-only, and that a lapsed sign-in fails a long recording. `test_local_development_does_not_claim_settings_models_are_read_only` failed red because `Choose the text analysis family` was absent. After the change, that paragraph names family, transcription, and model choice, and the long-recording paragraph names a refused key. Live Settings remained NVIDIA NIM and Fish Audio, with Fast passes and Long reasoning as choosable models. Worker suite: 582 passed, 1 skipped. API: 128. Jev: 30. Contracts: 11. Portal: 165. Typecheck clean.

## .env.example names NIM and Fish as the local keys (2026-12-29)

**Decision.** The example env file names NVIDIA NIM and Fish Audio as the local analysis keys. `AWS_BEDROCK_*` names stay as start-script presence checks and no longer pin Sonic, Pegasus, or Claude. Provider comments name NIM and Fish.

**Verified:** `.env.example` called `AWS_BEDROCK_API_KEY` an Amazon Bedrock bearer token, pinned `amazon.nova-2-5-sonic`, `twelvelabs.pegasus-1-5-v1:0`, and `claude-haiku-5-5`, and treated NIM and Fish keys as optional. `test_env_example_names_nim_and_fish_as_the_local_keys` failed red because `Amazon Bedrock bearer token` was still present. After the change, `NVIDIA_NIM_API_KEY_1` and `FISH_AUDIO_API_KEY_1` are listed as the local keys, and those AWS model ids are gone. Worker suite: 582 passed, 1 skipped. API: 129. Jev: 30. Contracts: 11. Portal: 165. Typecheck clean.

## Model routing names NIM and OpenRouter for frame reading (2026-12-29)

**Decision.** Frame reading uses NIM Super VL when the text family is NIM or Groq, and OpenRouter Super VL when that family is chosen. The routing doc no longer says Bedrock otherwise.

**Verified:** `docs/model-routing.md` said frame reading uses Bedrock otherwise. `test_model_routing_does_not_claim_frame_reading_uses_bedrock_otherwise` failed red because that clause was still present. After the change, the sentence names NIM Super VL and OpenRouter Super VL. Worker suite: 582 passed, 1 skipped. API: 130. Jev: 30. Contracts: 11. Portal: 165. Typecheck clean.

## Local boot requires NIM and Fish keys (2026-12-29)

**Decision.** `scripts/start-local.sh` requires `NVIDIA_NIM_API_KEY_1` and `FISH_AUDIO_API_KEY_1`. Bedrock env names are optional leftovers. Trace T1, README, and `.env.example` match that boot check.

**Verified:** `REQUIRED_NAMES` still listed `AWS_BEDROCK_API_KEY` and the Sonic, Pegasus, and Claude pins. `test_start_local_requires_nim_and_fish_keys_not_bedrock_names` failed red because `NVIDIA_NIM_API_KEY_1` was absent from that list. After the change, local boot started with the NIM and Fish keys, health was 200/200/200, Settings remained NVIDIA NIM and Fish Audio, and Kollab still opened NIM, 3 speakers, Needs a check. Worker suite: 582 passed, 1 skipped. API: 131. Jev: 30. Contracts: 11. Portal: 165. Typecheck clean.

## Settings stores the NVIDIA NIM key (2026-12-29)

**Decision.** The writable analysis key on Settings is `NVIDIA_NIM_API_KEY_1`, labelled NVIDIA NIM key. `AWS_BEDROCK_API_KEY` is no longer a Settings field.

**Verified:** Live Settings Keys listed Analysis service key and had no NVIDIA NIM key field. `only the settings the worker reads are writable` failed red because the editable keys still included `AWS_BEDROCK_API_KEY` and omitted `NVIDIA_NIM_API_KEY_1`. After the change, live Settings shows NVIDIA NIM key with a key already saved, and Analysis service key is gone. NVIDIA NIM and Fish Audio remained selected. Worker suite: 582 passed, 1 skipped. API: 131. Jev: 30. Contracts: 11. Portal: 165. Typecheck clean.

## Video transcript joins stored screens (2026-12-29)

**Decision.** `raw_transcript.video` joins screen titles when screens are stored. Observation statements remain the fallback when no screens exist. A live Pegasus scan is still not started.

**Verified:** A meeting with two screens and no observations projected an empty video transcript. `test_video_transcript_joins_screen_text_when_observations_are_missing` failed red with `''` against `Friday\nSecond screen`. After the change, that projection joins the screen titles. Live Kollab now projects 77 video lines for 77 screens. Transcript still reads `What was shown on screen (77)`. Worker suite: 582 passed, 1 skipped. API: 133. Jev: 30. Contracts: 11. Portal: 165. Typecheck clean.

## Settings GET no longer returns Sonic, Pegasus, or Claude pins (2026-12-29)

**Decision.** The Settings catalog keeps only the keys the worker reads. Deployment GET returns no model pins. ModelChoice still shows the live transcription, picture, and reasoning models.

**Verified:** Live GET `/api/settings` still returned `AWS_BEDROCK_TRANSCRIBE` `amazon.nova-2-5-sonic`, `AWS_BEDROCK_MEETING` `twelvelabs.pegasus-1-2-v1:0`, and Claude Haiku reasoning pins. `settings catalog does not keep Sonic, Pegasus, or Claude release pins` failed red because those AWS keys were still in SETTINGS. After the change, live GET returns only the six service keys. Settings remained NVIDIA NIM and Fish Audio, with pins `transcribe-2-pro` and `nvidia/nemotron-3.5-super-vl-120b-a12b`. Worker suite: 582 passed, 1 skipped. API: 133. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Skipped picture-event scan no longer stores an AWS Bedrock note (2026-12-29)

**Decision.** A skipped live picture-event scan stores a note that keeps the `Visual analysis was skipped` prefix and names frames. The note does not name AWS, Bedrock, or Pegasus. The local S3 skip uses the same sentence.

**Verified:** A NIM+Fish video assemble stored `Visual analysis was skipped because the video event scan uses AWS Bedrock`. The local S3 skip stored `Bedrock cannot access`. With no screens, that AWS sentence became `raw_transcript.video`. `test_a_skipped_picture_event_scan_does_not_store_an_aws_bedrock_note` failed red on both routes. After the change, both routes store `Visual analysis was skipped because a live picture-event scan is not started; on-screen text and names are still read from frames.` Live Kollab still opens NIM, Needs a check, 3 speakers, and Transcript still reads `What was shown on screen (77)`. Worker suite: 584 passed, 1 skipped. API: 133. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Next steps no longer claims every pipeline run fails on Sonic (2026-12-29)

**Decision.** The handover names NVIDIA NIM and Fish Audio as the live local providers. A confirming run uses this repo and `scripts/start-local.sh`. Bedrock, Sonic, and Pegasus stay unused.

**Verified:** `docs/next-steps.md` still said every pipeline run fails at the first model call with `sonic HTTP 403`, and the confirming run still pointed at `/Users/liamle/Downloads/Axion/meeting` and `start-local-minio.sh`. `test_next_steps_does_not_claim_every_pipeline_run_fails_on_sonic` failed red on that Sonic sentence. After the change, What is blocking names NIM and Fish, and those old paths are gone. Worker suite: 584 passed, 1 skipped. API: 134. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Component inventory names Fish and NIM, not live Sonic or Pegasus (2026-12-29)

**Decision.** The inventory names Fish, ElevenLabs, NIM, Groq, and OpenRouter as the live clients. Sonic, Bedrock transport, and Pegasus stay listed as Partial because they are not on the normal local path.

**Verified:** `COMPONENT_INVENTORY.md` listed `SonicClient.transcribe` and `PegasusClient.analyze` as Implemented and never named `FishClient` or `NimTransport`. `test_component_inventory_names_fish_and_nim_not_live_sonic_or_pegasus` failed red because `FishClient` was absent. After the change, those live clients are named and the Sonic and Pegasus rows read Partial. Live Kollab Evidence still reads `Not analysed: Audio and video, Documents mentioned.` Worker suite: 584 passed, 1 skipped. API: 135. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Next steps scoring no longer requires a Haiku evaluator (2026-12-29)

**Decision.** The confirming-run score uses a blind NVIDIA NIM evaluator. Haiku and other AWS models stay unused.

**Verified:** `docs/next-steps.md` still said `One blind Haiku evaluator per recording`. `test_next_steps_scoring_does_not_require_a_haiku_evaluator` failed red because the scoring section did not name NVIDIA NIM. After the change, that section names a blind NVIDIA NIM evaluator and tells the reader not to use Haiku or another AWS model. Worker suite: 584 passed, 1 skipped. API: 136. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Model routing title no longer leads with AWS Bedrock (2026-12-29)

**Decision.** The routing doc title names NVIDIA NIM, Groq, OpenRouter, Fish Audio, and ElevenLabs. The body still says AWS Bedrock is listed and not offered.

**Verified:** `docs/model-routing.md` title was still `Model routing: AWS Bedrock, NVIDIA NIM, Groq and OpenRouter`. `test_model_routing_title_does_not_lead_with_aws_bedrock` failed red because `Fish Audio` was absent from the title. After the change, the title names the live families. Worker suite: 584 passed, 1 skipped. API: 137. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Architecture preservation ledger names the current git baseline (2026-12-29)

**Decision.** The architecture pack records branch `main`, HEAD `d09cd2a`, and a dirty working tree. The October branch and `648c9ed` stay out of that ledger.

**Verified:** `ARCHITECTURE.md` still named `quotient/walkaway-digest-and-hardening`, HEAD `648c9ed`, and dirty files none. `test_architecture_preservation_ledger_names_the_current_git_baseline` failed red on that October branch. After the change, the ledger matches live git, and G9 names `d09cd2a`. Worker suite: 584 passed, 1 skipped. API: 138. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Next steps no longer claims the October branch is unpushed (2026-12-29)

**Decision.** State of the repository names branch `main`, HEAD `d09cd2a`, a dirty working tree, and the current suite counts.

**Verified:** `docs/next-steps.md` still said branch `quotient/walkaway-digest-and-hardening` was not pushed, 29 commits ahead of `main`, and `main` is unchanged. `test_next_steps_does_not_claim_the_october_branch_is_unpushed` failed red on that October branch. After the change, that section names `main` and `d09cd2a`. Worker suite: 584 passed, 1 skipped. API: 139. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Architecture gaps G1 no longer claims README says meeting state is in process memory (2026-12-29)

**Decision.** G1 quotes the current README meeting-state row: local `.local/run/meetings.json`, and `state/meetings.json` outside local mode. DynamoDB stays unused for those rows.

**Verified:** `ARCHITECTURE_GAPS.md` G1 still attributed `Meeting state in API process memory` to README Known limitations. `test_architecture_gaps_g1_does_not_claim_readme_says_process_memory` failed red on that sentence. After the change, G1 names the current README paths. Worker suite: 584 passed, 1 skipped. API: 140. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## A stored meeting with no recorded provider is no longer projected as NIM (2026-12-29)

**Decision.** Projection keeps a known stored family. A missing or unknown provider stays empty, so the portal does not name NIM for an analysis that never recorded it.

**Verified:** Stored Kollab has no `model_provider` key, and `project_meeting` invented `nim`. `test_a_stored_meeting_with_no_recorded_provider_is_not_projected_as_nim` failed red because the projected provider was `nim`. After the change, that projection is empty. Live Kollab header reads Needs a check, 1 h 21 min, 3 speakers, with no NIM badge. Worker suite: 584 passed, 1 skipped. API: 141. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Visual lenses now receive stored screens (2026-12-29)

**Decision.** Cross-modal and documentary see the screens read from the picture, plus supported claims. The other eight lenses stay claims-only. A visual `none_in_transcript` is still remapped to `not_evaluated` when screens exist.

**Verified:** `run_lenses` sent only claims, and the two visual prompts included only `supported_claims`. `test_visual_lenses_receive_stored_screens` failed red because `screens` was not a parameter. `test_visual_lens_prompts_include_screens` failed red because the prompts did not include screens. After the change, those two lenses receive the stored screen title and text. Live Kollab still projects both visual dimensions as `not_evaluated` until a fresh analysis. Worker suite: 585 passed, 1 skipped. API: 142. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## A local NIM+Fish video analysis no longer uploads the recording to AWS (2026-12-29)

**Decision.** While a live picture-event scan is not started, assemble skips the AWS S3 upload. A local MinIO endpoint still receives a playback copy. Frames still read the local file.

**Verified:** Confirming Kollab meeting `GHdoLRCdEQTSr05N` used NIM and Fish, reached `analysis stage: upload`, and failed with the AWS sign-in sentence. The API log named `S3 upload failed: AWS session expired`. `test_a_video_assemble_does_not_upload_when_the_picture_event_scan_is_not_started` failed red on that same upload error. After the skip, a new confirming meeting `xkTTn9utQq8sY8jG` logged `pcm`, `fish`, `diarization`, `frames`, and `pegasus_skipped`, with no upload stage. Worker suite: 586 passed, 1 skipped. API: 142. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Frame reading no longer falls back to a text-only NIM model (2026-12-29)

**Decision.** NIM and Groq frame reading keep Super VL as the primary vision model and fall back to Nano Omni. Laguna and GLM stay text fallbacks only.

**Verified:** Confirming meeting `xkTTn9utQq8sY8jG` reached frames, Super VL returned HTTP 429 and 503, then Laguna returned HTTP 400 `format rejected`, and the meeting failed with the NIM exhausted sentence. `test_nim_frame_reading_does_not_fall_back_to_a_text_only_model` failed red because the fallback was `poolside/laguna-xs-2.1`. After the change, that fallback is Nano Omni. Worker suite: 587 passed, 1 skipped. API: 142. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Local playback streams the recording from disk (2026-12-29)

**Decision.** With no local S3 endpoint, a local meeting plays from the derivatives file on this computer. The player reads `/local/media/<meeting_id>` on loopback. MinIO and AWS still sign a bucket URL when an endpoint or a non-local environment is set.

**Verified:** Live Kollab Overview stayed on `Loading the recording…`. The disk file existed. `aws s3 presign` returned 255 because the AWS session had expired, and `media_url` returned None. `test_local_playback_uses_the_disk_file_when_there_is_no_s3_endpoint` failed red because `media_url` still called AWS presign. After the change, that URL is the local disk route. Live HEAD returned 200 `video/mp4`, Range returned 206, and the Overview player reached `readyState` 4 at 1920×1080. A topic click played the recording. Worker suite: 588 passed, 1 skipped. API: 144. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Local portal upload writes the recording to disk (2026-12-29)

**Decision.** With no local S3 endpoint, Start analysis PUTs the recording to this computer. The worker reads that file. MinIO and AWS still sign a bucket PUT when an endpoint or a non-local environment is set.

**Verified:** Live `submit_meeting` for a portal filename failed with a botocore login-provider error, and the task said `Meeting submission failed.` `test_local_upload_target_does_not_sign_aws_when_there_is_no_s3_endpoint` failed red because `upload_target` still called AWS presign. `test_local_upload_route_stores_the_file_on_disk` failed red with HTTP 404. After the change, a live task waited for the recording, a loopback PUT returned 200, and the file landed on disk. The probe task was cancelled, and the meetings list still holds only Kollab. Worker suite: 590 passed, 1 skipped. API: 146. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Local context upload writes the reference file to disk (2026-12-29)

**Decision.** With no local S3 endpoint, adding a reference file PUTs it to this computer. The worker reads that file. MinIO and AWS still sign a bucket PUT when an endpoint or a non-local environment is set.

**Verified:** Live `prepare_context` returned JSON-RPC `-32603` Internal error. Direct `prepare_context` raised `MissingDependencyException` from the AWS login credential provider. `test_local_prepare_context_does_not_sign_aws_when_there_is_no_s3_endpoint` failed red because it still called AWS presign. `test_local_context_route_stores_the_reference_file` failed red with HTTP 404. After the change, the target is a local context URL and the route stores the file. Worker suite: 591 passed, 1 skipped. API: 147. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## MCP names local uploads as disk PUTs (2026-12-29)

**Decision.** MCP.md and the live tool catalog call a local upload an upload target. On this computer with no S3 endpoint, that PUT writes the file to disk. MinIO and AWS still use a short-lived signed PUT.

**Verified:** MCP.md `prepare_context` still said it reserved a signed upload target and that the tool returned an error without object storage. The live catalog still said `Reserve signed upload targets`. `test_mcp_does_not_claim_local_uploads_are_signed_object_storage_puts` failed red on that wording. After the change, the portal MCP page and live `tools/list` say upload target, and the contract says the local PUT writes the file to disk. Worker suite: 591 passed, 1 skipped. API: 148. Jev: 30. Contracts: 11. Portal: 166. Typecheck clean.

## Local MCP and API pages keep the local HTTP URL on first paint (2026-12-29)

**Decision.** A missing page location is treated as loopback. The local MCP page names `http://127.0.0.1:8080/mcp` as the local default, and the local API page names `http://127.0.0.1:8080`. Staging still uses the load balancer when the page host is the staging host.

**Verified:** Live `/mcp` first paint showed the staging load balancer URL labeled `Local default.` `httpMcpUrl(null)` returned that same staging URL. `a missing location keeps the local HTTP MCP URL` failed red on that value. After the change, live `/mcp` first paint shows `http://127.0.0.1:8080/mcp`, and `/api` shows `http://127.0.0.1:8080`. Worker suite: 591 passed, 1 skipped. API: 148. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## API contract names local public uploads as disk PUTs (2026-12-29)

**Decision.** API.md calls a public upload an upload target. On this computer with no S3 endpoint, that PUT writes the file to disk. MinIO and AWS still use a short-lived signed PUT.

**Verified:** Live `POST /v1/jobs` returned 202 `awaiting_upload` with a loopback `/local/upload` URL and no query string. A 12-byte PUT returned 200. The probe job was cancelled, the probe file was removed, and the meetings list still holds only Kollab. API.md still said signed `PUT`, signed URLs, and a Bucket participant. `test_api_contract_does_not_claim_local_uploads_are_signed_bucket_puts` failed red on that wording. After the change, the portal API page says upload target and that the local PUT writes the file to disk. Worker suite: 591 passed, 1 skipped. API: 149. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## Execution traces name local portal upload as a disk PUT (2026-12-29)

**Decision.** Trace T2 says the portal PUTs to the upload URL. On this computer with no S3 endpoint, that PUT writes the file to disk. MinIO and AWS still use a short-lived signed PUT.

**Verified:** EXECUTION_TRACES T2 step 6 still said `portal PUT to signed URL`. `test_execution_traces_do_not_claim_local_portal_upload_uses_a_signed_url` failed red on that wording. After the change, the trace names the disk PUT. Worker suite: 591 passed, 1 skipped. API: 150. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## README and MCP name local uploads as Quotient storage (2026-12-29)

**Decision.** Context files are stored under `context/`. On this computer with no S3 endpoint, that PUT writes the file to disk. The live `object_key` description names Quotient storage.

**Verified:** Live `tools/list` still said `Object key of the uploaded media in the Quotient media bucket.` README still said context files are stored in the media bucket under `context/`. `test_docs_and_mcp_do_not_claim_local_uploads_live_in_the_media_bucket` failed red on the README sentence. After the change, live `tools/list` says Quotient storage, and README names the local disk PUT. Worker suite: 591 passed, 1 skipped. API: 151. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## Master diagram names local disk for media and uploads (2026-12-29)

**Decision.** The master diagram stores local uploads, context, and playback on disk. S3 and MinIO stay on the diagram for when an endpoint is set.

**Verified:** `01-master-system.mmd` still sent ingest and the port only to `S3 / MinIO`. `test_master_diagram_names_local_disk_for_media_and_uploads` failed red because the diagram did not name local disk. After the change, ingest and the port go to local disk, and S3/MinIO is an endpoint-only edge. Worker suite: 591 passed, 1 skipped. API: 152. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## MCP names upload_complete as an open upload (2026-12-29)

**Decision.** `upload_complete` is false while the upload is still open. The catalog and MCP.md no longer call that a multipart upload.

**Verified:** Live `tools/list` and the portal MCP page still said `false while the multipart upload is still open.` `test_mcp_does_not_claim_submit_meeting_uses_a_multipart_upload` failed red on that wording. After the change, live `tools/list` says `False while the upload is still open.`, and the MCP page no longer says multipart. Worker suite: 591 passed, 1 skipped. API: 153. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## Incomplete-upload elicitation names the upload URL (2026-12-29)

**Decision.** When a task waits for a recording, the elicitation tells the client to upload to the upload URL. A local disk PUT is unsigned, so the message does not call that URL signed.

**Verified:** A TestClient disk target still produced `Upload the recording to the signed URL, then confirm.` `test_incomplete_upload_elicitation_does_not_call_a_local_disk_put_a_signed_url` failed red on that sentence. After the change, the live elicitation says `Upload the recording to the upload URL, then confirm.`, and the upload URL is a loopback `/local/upload` PUT with no query. The probe task was cancelled. Meetings still hold only Kollab. Worker suite: 591 passed, 1 skipped. API: 154. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## MCP elicitation names upload targets without requiring object storage (2026-12-29)

**Decision.** MCP.md says the elicitation carries `params.upload` when an upload target can be issued, including local disk. When no target is issued, the client names a completed `derivatives/` key.

**Verified:** The live portal MCP page still said `When upload storage is configured` and `Without object storage (command-line use) the previous contract holds.` `test_mcp_does_not_claim_elicitation_upload_targets_need_object_storage` failed red on that wording. After the change, the MCP page says an upload target can be issued, and that a missing target means naming a `derivatives/` key. Worker suite: 591 passed, 1 skipped. API: 155. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## Component inventory names local disk storage helpers (2026-12-29)

**Decision.** The inventory storage row names local disk helpers and presign helpers. Local disk is the default path when no S3 endpoint is set.

**Verified:** `COMPONENT_INVENTORY.md` still listed `Storage / S3` with `download` and presign helpers. `test_component_inventory_names_local_disk_storage_helpers` failed red on that row. After the change, the row names `local_disk_mode` and `local_object_path`. Worker suite: 591 passed, 1 skipped. API: 156. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## Execution traces name local disk playback during ingest (2026-12-29)

**Decision.** T5 says PCM and silence always run. With no S3 endpoint, playback streams the recording from local disk. With MinIO, a playback copy is stored.

**Verified:** T5 step 2 still said `optional S3 derivative clip`. `test_execution_traces_do_not_claim_ingest_always_makes_an_s3_derivative_clip` failed red on that wording. After the change, T5 names local disk playback and the MinIO copy. Worker suite: 591 passed, 1 skipped. API: 157. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## Execution traces quote the current README meeting-state rows (2026-12-29)

**Decision.** T10 quotes the current README: local meetings live in `.local/run/meetings.json`, and staging rows live in `state/meetings.json`. DynamoDB stays unused for those rows.

**Verified:** T10 step 2 still said README Known limitations claim `Meeting state in API process, not DynamoDB`. `test_execution_traces_do_not_claim_readme_says_process_memory` failed red on that quote. After the change, T10 names both meetings.json stores. Worker suite: 591 passed, 1 skipped. API: 158. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## README status names the deployed staging stack (2026-12-29)

**Decision.** The README status line says the AWS staging stack is deployed in Sydney. The product stays pre-release and not ready for production.

**Verified:** The status line still said `It is not deployed`, while Known limitations and the Deployment section said the staging stack is deployed in Sydney. `test_readme_status_does_not_claim_quotient_is_not_deployed` failed red on that sentence. After the change, the status line names the deployed staging stack. Worker suite: 591 passed, 1 skipped. API: 159. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## OpenRouter frames fall back to Particle (2026-12-29)

**Decision.** OpenRouter Super VL stays the primary frame model. When that host returns 503, frame reading falls back to Particle. NIM and Groq still fall back to Nano Omni.

**Verified:** OpenRouter Super VL read text and returned HTTP 503 on a real Kollab jpeg. Particle read that jpeg and returned a valid `meeting.frame.v1` object. `vision_fallback("openrouter")` was `None`, so `test_openrouter_frame_reading_falls_back_to_particle` failed red on `None == 'particle-ai/particle-1:free'`. After the change, a live Super VL request with the Particle fallback recovered from HTTP 503 and returned a valid frame reading. A confirming OpenRouter+Fish Kollab analysis is running. Worker suite: 592 passed, 1 skipped. API: 160. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## Storage header names local disk uploads (2026-12-29)

**Decision.** The storage module header says a local PUT with no S3 endpoint writes the file to disk. MinIO and AWS still use a short-lived signed PUT.

**Verified:** The header still said the browser uploads straight to object storage with a short-lived signed PUT. `test_storage_header_does_not_claim_local_uploads_always_use_a_signed_object_storage_put` failed red on that sentence. After the change, the header names the disk PUT and the signed PUT. Worker suite: 592 passed, 1 skipped. API: 161. Jev: 30. Contracts: 11. Portal: 167. Typecheck clean.

## Portal progress test names the current frame-reading sentence (2026-12-29)

**Decision.** The portal phase test maps the worker sentence `Streaming audio transcription and reading the picture from video frames`. The leftover MinIO visual-unavailable sentence is gone.

**Verified:** `present.test.ts` still mapped `Streaming audio transcription; visual analysis is unavailable on local MinIO`, while the live confirming run emitted the current frame-reading sentence. After the change, the phase test uses the current sentence. Portal: 167. Typecheck clean.

## Portal comments name upload targets (2026-12-29)

**Decision.** Portal upload comments say upload target and upload URL. Local disk PUTs are unsigned. MinIO and AWS still use a signed PUT on the same URL field.

**Verified:** `client.ts` still said signed target, and `upload.ts` still said signed URL and signed target. `portal upload comments do not call local upload targets signed` failed red on that wording. After the change, the comments name the upload target and upload URL. Worker suite: 592 passed, 1 skipped. API: 161. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Free-host 429 retries instead of exhausting the meeting (2026-12-29)

**Decision.** A temporary HTTP 429 cools the key, waits, and retries until the deadline. It does not fail the meeting as exhausted keys. NIM uses the same retry.

**Verified:** Confirming meeting `4fD_GsbOk7KMD8T2` failed at frames with `openrouter-exhausted: particle-ai/particle-1:free: HTTP 429`. `test_a_429_then_success_is_retried_instead_of_exhausting` failed red on that same exhaustion. After the change, the retry Kollab run `xPKcP99g6cepwQHB` stayed working through Particle 429s, finished frames, and reached claim extraction. That retry later failed during counter-evidence with `openrouter-exhausted: rate limited` after the 60-second wait budget ran out. A fresh Particle probe still returned HTTP 429. Original Kollab `vMXMY-fqe2sxPGzO` stayed `needs_review`. Worker suite: 594 passed, 1 skipped. API: 161. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## A long free-host 429 burst waits instead of failing as rate limited (2026-12-29)

**Decision.** Groq and OpenRouter wait up to ten minutes on HTTP 429. Each model gets its own wait window, so a rate-limited primary does not expire the fallback.

**Verified:** Confirming meeting `xPKcP99g6cepwQHB` failed with `openrouter-exhausted: rate limited` after Particle and Super VL stayed on HTTP 429. `test_a_429_burst_longer_than_four_minutes_still_retries` failed red on that same exhaustion. After the change, that test and `test_a_429_primary_does_not_expire_the_fallback_wait` passed. Original Kollab `vMXMY-fqe2sxPGzO` stayed `needs_review`. Worker suite: 596 passed, 1 skipped. API: 162. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## MCP jobs comments name an upload target, not a signed upload (2026-12-29)

**Decision.** The issued-upload comment says the portal asks for an upload target first. On this computer with no S3 endpoint, that PUT writes the file to disk. MinIO and AWS still use a short-lived signed PUT.

**Verified:** `jobs.py` still said `asks for a signed upload first`. `test_mcp_jobs_comments_do_not_claim_the_portal_asks_for_a_signed_upload_first` failed red on that wording. After the change, the comment names the upload target and the disk PUT. Worker suite: 596 passed, 1 skipped. API: 163. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Storage comments name the upload cap and upload URL (2026-12-29)

**Decision.** The 5 GB cap and the download reuse note name the upload cap and the upload URL. A local disk PUT uses those same limits. MinIO and AWS still use a signed PUT.

**Verified:** `storage.py` still said `single signed PUT limit` and `signed upload URL stays valid`. `test_storage_comments_do_not_call_the_local_upload_cap_or_reuse_a_signed_put` failed red on the cap comment. After the change, the comments name the upload cap and the upload URL. Worker suite: 596 passed, 1 skipped. API: 164. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Upload-cap comments name an upload PUT, not only a signed PUT (2026-12-29)

**Decision.** Ingest and submit comments say an upload PUT does not bind Content-Length. A local disk PUT has the same unbound size. MinIO and AWS still use a signed PUT.

**Verified:** `ingest.py` still said `The signed PUT does not bind Content-Length`. `test_upload_cap_comments_do_not_claim_only_a_signed_put_can_exceed_content_length` failed red on that sentence. After the change, the ingest, API port, and worker port comments name an upload PUT. Worker suite: 596 passed, 1 skipped. API: 165. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Ingest comments name local disk, then MinIO or AWS (2026-12-29)

**Decision.** A missing recording is read from local disk first. With MinIO or AWS, it is copied from object storage. Local mode has no media bucket.

**Verified:** `ingest.py` still said a missing derivatives file is copied `from the media bucket`. `test_ingest_comments_do_not_claim_a_missing_local_file_is_copied_from_the_media_bucket` failed red on that sentence. After the change, the ingest and port comments name local disk, then MinIO or AWS. Next steps no longer claims Particle can read frames while vision is down. Worker suite: 596 passed, 1 skipped. API: 167. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Execution traces T3 names open_source and local disk (2026-12-29)

**Decision.** A derivatives submit reads the recording with `open_source`. The file is read from local disk when it is there. Otherwise it is copied from MinIO or AWS object storage.

**Verified:** T3 step 2 still named only `loop/ingest.resolve_object`. `test_execution_traces_t3_names_open_source_and_local_disk_then_object_storage` failed red on that step. After the change, T3 names `open_source`, local disk, then MinIO or AWS. Worker suite: 596 passed, 1 skipped. API: 168. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Live Kollab meeting still opens Needs a check, 1 h 21 min, 3 speakers. Settings still has NVIDIA NIM and Fish Audio selected.

## Next steps names NIM Super VL vision as 503 (2026-12-29)

**Decision.** The blocking paragraph names the latest Super VL vision result. NIM Super VL vision is 503. Nano Omni vision timed out. OpenRouter Super VL and Particle are returning HTTP 429.

**Verified:** The blocking paragraph still said `NIM Super VL vision is still 429/503`. The live probe returned HTTP 503. `test_next_steps_blocking_paragraph_names_nim_super_vl_vision_as_503` failed red on `429/503`. After the change, the blocking paragraph matches the confirming-run paragraph. Worker suite: 596 passed, 1 skipped. API: 169. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and README name staging as Lambda behind CloudFront (2026-12-29)

**Decision.** Staging runs Lambda api, web, and worker behind CloudFront. An ECS cluster is retained for on-demand Fargate jobs. Deploy is documented in staging.md.

**Verified:** ARCHITECTURE.md still said `ECS (api/web/worker)` and `no deploy in repo`. README Deployment still named an application load balancer and Fargate services. The master and infra diagrams still drew ECS Fargate and an ALB. `test_docs_name_staging_as_lambda_behind_cloudfront` failed red on `ECS (api/web/worker)`. After the change, those docs name Lambda behind CloudFront. Worker suite: 596 passed, 1 skipped. API: 170. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture gaps G7 names CloudFront HTTPS (2026-12-29)

**Decision.** Staging TLS is CloudFront HTTPS in front of Lambda Function URLs. Cognito callbacks stay `http://localhost:3000`.

**Verified:** G7 still said `ALB HTTP port 80, no ACM in template`. `cluster.py` has no ApplicationLoadBalancer and redirects viewers to HTTPS. `test_architecture_gaps_g7_does_not_claim_staging_is_alb_http` failed red on that ALB sentence. After the change, G7 names CloudFront HTTPS. Worker suite: 596 passed, 1 skipped. API: 171. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Portal and partner contracts name CloudFront, not the retired load balancer (2026-12-29)

**Decision.** Staging MCP and API origins are CloudFront HTTPS. An HTTPS staging page keeps that page URL. Local pages keep `http://127.0.0.1:8080`.

**Verified:** An HTTPS CloudFront page still resolved `httpMcpUrl` to the retired ALB HTTP URL. MCP.md and API.md still listed that ALB as the staging origin. The origin test failed red on the ALB URL. After the change, the HTTPS page keeps the CloudFront MCP URL, and the contracts name CloudFront. Worker suite: 596 passed, 1 skipped. API: 172. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Live local MCP, API, and Settings pages no longer name the load balancer.

## Cognito and the stack description name CloudFront (2026-12-29)

**Decision.** The Cognito resource indicator is the CloudFront MCP URL. The staging stack description names Lambda behind CloudFront.

**Verified:** `pool.py` still said `MCP URL on the ALB`. `app.py` still described the stack as Fargate. `test_cognito_and_stack_description_name_cloudfront_not_the_retired_load_balancer` failed red on the ALB sentence. After the change, the Cognito header names CloudFront and the stack description names Lambda behind CloudFront. Worker suite: 596 passed, 1 skipped. API: 173. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Staging doc names Lambda and CloudFront, not retired ECS updates (2026-12-29)

**Decision.** Staging runs Lambda behind CloudFront. Operators ship with Lambda image updates. The later staging sections name four tables, three repositories, and no NAT gateway.

**Verified:** `staging.md` still ran `aws ecs update-service` and said the ALB HTTP endpoint was fully operational. `test_staging_doc_does_not_instruct_retired_ecs_or_alb_updates` failed red on that command. After the change, those later sections name Lambda and CloudFront. Worker suite: 596 passed, 1 skipped. API: 174. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Staging soak and VPC comments name Lambda and no NAT (2026-12-29)

**Decision.** A full 84-minute meeting is a manual long-job run on the Lambda worker or a one-off Fargate task. The VPC has no NAT gateway.

**Verified:** `staging.md` still said a full meeting is a manual start of the state machine. `vpc.py` still commented `One NAT` while `nat_gateways=0`. `compute/__init__.py` still said `Staging Fargate constructs`. `test_staging_and_vpc_do_not_claim_a_state_machine_start_or_one_nat` failed red on the state-machine sentence. After the change, those comments name the Lambda path and no NAT. Worker suite: 596 passed, 1 skipped. API: 175. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## CDK comments name Lambda roles and retained Fargate tasks (2026-12-29)

**Decision.** Staging roles are assumed by Lambda and the retained Fargate tasks. The stack composes Lambda behind CloudFront, retained Fargate tasks, and the retained state machine.

**Verified:** `roles.py` still said `Three ECS task roles`. `stack.py` still said `IAM, Fargate, the coarse DAG`. `ARCHITECTURE_GAPS.md` still said `No live staging ECS or Bedrock calls`. `test_cdk_comments_name_lambda_roles_not_an_ecs_only_compose_path` failed red on the ECS roles sentence. After the change, those comments name Lambda. Worker suite: 596 passed, 1 skipped. API: 176. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Live Kollab still opens Needs a check, 1 h 21 min, 3 speakers, and the recording plays.

## Ingest comments name Fish, frames, and a skipped Pegasus scan (2026-12-29)

**Decision.** Assemble prepares the file on three threads, then runs Fish Audio or ElevenLabs, diarization, and frames together. A live Pegasus scan is not started. Sonic is refused.

**Verified:** `ingest.py` still said `run Sonic and Pegasus together`. `test_ingest_comments_do_not_claim_sonic_and_pegasus_run_together` failed red on that sentence. After the change, the comment names Fish or ElevenLabs, diarization, and frames. Worker suite: 596 passed, 1 skipped. API: 177. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Live Kollab Overview and Insights still show Needs a check, 1 h 21 min, 3 speakers.

## Auth metadata comments name CloudFront (2026-12-29)

**Decision.** The portal origin allow list always includes the resource URL origin. `ALB_ORIGIN` still carries the CloudFront URL.

**Verified:** `metadata.py` still said `The browser on the load balancer sends Origin http://<alb>`. `test_auth_metadata_comments_name_cloudfront_not_the_retired_load_balancer` failed red on that sentence. After the change, the comment names CloudFront and keeps `ALB_ORIGIN`. Worker suite: 596 passed, 1 skipped. API: 178. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Roles and idle comments name the Lambda worker path (2026-12-29)

**Decision.** Local analysis still runs inside the API process. Staging analysis runs on the worker Lambda or a one-off Fargate task.

**Verified:** `roles.py` and `idle.py` still said the meeting loop still runs inside the API process. `test_roles_and_idle_do_not_claim_the_meeting_loop_runs_inside_the_api_process` failed red on that sentence. After the change, those comments name the staging Lambda or Fargate worker. Worker suite: 596 passed, 1 skipped. API: 179. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Live Insights still shows Needs a check, 1 h 21 min, 3 speakers.

## Architecture gaps G2 names the Lambda worker path (2026-12-29)

**Decision.** Local analysis is `Port._analyze` in the API process. Staging SQS invokes `lambda_runner.handler`, which starts a one-off Fargate task or runs `port._analyze` in the worker Lambda. Application source does not start the state machine.

**Verified:** G2 still said the implemented analysis path is a daemon thread in the API process, and that staging queue use is not evidenced. `test_architecture_gaps_g2_names_the_lambda_worker_not_only_a_local_daemon_thread` failed red on that daemon-thread sentence. After the change, G2 names `lambda_runner` and the Lambda or Fargate worker. Worker suite: 596 passed, 1 skipped. API: 180. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture gaps G3 names the worker Lambda fallback (2026-12-29)

**Decision.** Staging SQS invokes `lambda_runner.handler`. It starts a one-off Fargate task when the long-job task is configured. Otherwise it runs `port._analyze` in the worker Lambda.

**Verified:** G3 still said the handler waits for the stored meeting row and then starts a one-off Fargate task. `test_architecture_gaps_g3_names_the_worker_lambda_fallback_not_only_fargate` failed red on that Fargate-only sentence. After the change, G3 names the Fargate path and the worker Lambda fallback. Worker suite: 596 passed, 1 skipped. API: 181. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Staging doc names the Fargate handoff, not a manual long-meeting run (2026-12-29)

**Decision.** The deployed worker Lambda hands each configured meeting to a one-off Fargate task. If that task cannot start, the worker Lambda runs the analysis itself.

**Verified:** `staging.md` still said to treat very long meetings as a manual run, and that the worker Lambda hands a long analysis to Fargate. `test_staging_doc_names_the_fargate_handoff_not_a_manual_long_meeting_run` failed red on the manual-run sentence. After the change, those sections name the Fargate handoff and the worker Lambda fallback. Worker suite: 596 passed, 1 skipped. API: 182. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture gaps G4 names current staging counts and Lambda compute (2026-12-29)

**Decision.** `docs/staging.md` matches CDK on four tables, three repositories, and five log groups. Compute is Lambda behind CloudFront. There is no API autoscaling max.

**Verified:** G4 still listed API autoscaling max pinned to 1 and said the human staging doc may be stale. `test_architecture_gaps_g4_does_not_claim_ecs_autoscaling_or_a_stale_staging_doc` failed red on the autoscaling row. After the change, G4 names Lambda compute and the current staging.md counts. Worker suite: 596 passed, 1 skipped. API: 183. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture map names the Fargate handoff and worker Lambda fallback (2026-12-29)

**Decision.** Staging SQS invokes the worker Lambda. A configured meeting is handed to a one-off Fargate task. If that task cannot start, the worker Lambda runs `port._analyze`.

**Verified:** `ARCHITECTURE.md` still said the Lambda worker uses a one-off Fargate task for long jobs, and that SQS starts a one-off Fargate task running `task_runner.py`. Diagram 10 still labelled Fargate for long jobs. `test_architecture_names_the_fargate_handoff_and_worker_lambda_fallback` failed red on the long-jobs label. After the change, those files name the Fargate handoff and the worker Lambda fallback. Worker suite: 596 passed, 1 skipped. API: 184. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Queue comments name Lambda visibility, not ECS scale-from-zero (2026-12-29)

**Decision.** The work queue uses 16 minute visibility. The worker Lambda consumes it through the SQS event source.

**Verified:** `queue.py` still commented 5 minute visibility, scale workers from zero, desired count, and SendTaskSuccess. `test_queue_comments_name_sixteen_minute_visibility_and_the_lambda_worker` failed red on the 5 minute sentence. After the change, the comments name the Lambda worker and 16 minute visibility. Worker suite: 596 passed, 1 skipped. API: 185. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture gaps G10 names the idle keep-alive and visual-idle helpers (2026-12-29)

**Decision.** `apps/worker/idle.py` is the worker image keep-alive. `apps/worker/media/idle.py` is visual-idle detection. The two modules are unrelated.

**Verified:** G10 still said the relationship between those files was not fully traced. `test_architecture_gaps_g10_names_idle_keepalive_not_untraced_media_idle` failed red on that sentence. After the change, G10 names the Dockerfile command and the visual-idle helpers. Worker suite: 596 passed, 1 skipped. API: 186. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Staging docs and cluster comments name the configured Fargate handoff (2026-12-29)

**Decision.** The retained Fargate worker task runs a configured meeting analysis. The chart sandbox is the other one-off Fargate task.

**Verified:** G3 still attributed `cluster.py` as one-off Fargate for long jobs. `staging.md` still said the cluster is retained for a long analysis and the chart sandbox. `cluster.py` still commented long-running batch jobs. `test_staging_docs_and_cluster_name_configured_fargate_not_long_jobs_only` failed red on the G3 long-jobs row. After the change, those files name the configured Fargate handoff. Worker suite: 596 passed, 1 skipped. API: 187. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Worker Dockerfile names the Lambda image and idle keep-alive (2026-12-29)

**Decision.** The worker image serves the worker Lambda, the retained Fargate analysis task, and the chart sandbox. The default command is `idle.py`, which stays up without reading SQS.

**Verified:** `apps/worker/Dockerfile` still said the service stays at zero tasks until the queue has depth. `test_worker_dockerfile_does_not_claim_an_ecs_service_stays_at_zero_tasks` failed red on that sentence. After the change, the header names Lambda, `idle.py`, and the retained Fargate tasks. Worker suite: 596 passed, 1 skipped. API: 188. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Next steps names current free vision status (2026-12-29)

**Decision.** A confirming Kollab run stays blocked until a free vision model reads an image. OpenRouter Super VL vision is 503. A Particle Kollab frame schema read returned HTTP 429.

**Verified:** `docs/next-steps.md` still said OpenRouter Super VL and Particle are returning HTTP 429. Latest probes: NIM Super VL vision 503, Nano Omni timed out, OpenRouter Super VL 503, Particle 200 on a red square, Particle Kollab schema 429. `test_next_steps_blocking_paragraph_names_nim_super_vl_vision_as_503` failed red on the old 429 sentence. After the change, the blocking and confirming-run paragraphs name the current statuses. Worker suite: 596 passed, 1 skipped. API: 188. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## API and web Dockerfiles name Lambda and CloudFront (2026-12-29)

**Decision.** The API Lambda serves MCP. Local analysis still runs in the API process. Staging analysis runs on the worker Lambda or a one-off Fargate task. CloudFront routes `/` to the portal Lambda.

**Verified:** `apps/api/Dockerfile` still said the API task serves MCP and runs the meeting loop, and that the process listens on 0.0.0.0 because the load balancer is not on loopback. `apps/web/Dockerfile` still said the staging load balancer was serving only the API. `test_api_and_web_dockerfiles_name_lambda_and_cloudfront_not_a_load_balancer` failed red on the API-task sentence. After the change, both headers name Lambda and CloudFront. Worker suite: 596 passed, 1 skipped. API: 189. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Execution traces T10 names the queue worker path (2026-12-29)

**Decision.** Staging SQS invokes `lambda_runner.handler`. A configured meeting is handed to a one-off Fargate task. If that task cannot start, the worker Lambda runs `port._analyze`. Local analysis still runs in the API process.

**Verified:** T10 still said staging has local-equivalent analysis threading and that the queue-orchestrated worker path is not verified in `apps/`. `test_execution_traces_t10_names_the_queue_worker_not_local_equivalent_threading` failed red on that sentence. After the change, T10 names `lambda_runner.handler`, Fargate, and the worker Lambda. Latest free vision probes: NIM Super VL 503, Nano Omni timed out, OpenRouter Super VL 503, Particle Kollab frame 429. Worker suite: 596 passed, 1 skipped. API: 190. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Cluster comments name the configured Fargate handoff, not long jobs only (2026-12-29)

**Decision.** The retained ECS cluster runs a configured meeting analysis and the chart sandbox.

**Verified:** `cluster.py` still said the cluster is retained for the chart sandbox and long jobs. `test_long_job.py` still said long analyses leave the 15-minute Lambda. `test_cluster_and_long_job_tests_name_configured_fargate_not_long_jobs_only` failed red on the cluster comment. After the change, both files name the configured Fargate handoff. Worker suite: 596 passed, 1 skipped. API: 191. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Ingest and public jobs comments name the analysis process and API Lambda (2026-12-29)

**Decision.** A seeded derivatives key is read by the analysis process. A finished public job has to survive the API Lambda or the local API process being replaced.

**Verified:** `ingest.py` still said the API task has no derivatives tree. `public/jobs.py` still said a finished result has to survive an API task being replaced. `test_ingest_and_public_jobs_do_not_call_the_api_an_api_task` failed red on the ingest sentence. After the change, those comments name the analysis process, the API Lambda, and the local API process. Worker suite: 596 passed, 1 skipped. API: 192. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Staging doc names the configured Fargate handoff for a full meeting (2026-12-29)

**Decision.** A full 84-minute meeting uses the configured Fargate handoff, or the worker Lambda if that task cannot start. It is not part of deploy or CI.

**Verified:** `staging.md` still said a full 84-minute meeting is a manual long-job run, and that the implemented analysis path is a one-off Fargate task for a long recording. `test_staging_doc_does_not_claim_a_full_meeting_is_a_manual_long_job_run` failed red on the manual long-job sentence. After the change, those sentences name the configured Fargate handoff and the worker Lambda fallback. Worker suite: 596 passed, 1 skipped. API: 193. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Next steps waits for schema reads to stay up (2026-12-29)

**Decision.** A confirming Kollab run waits until free vision schema reads stay up. One Particle Kollab schema read validated. The next Particle schema read returned HTTP 429.

**Verified:** `docs/next-steps.md` still said the confirming run is blocked until a free vision model reads an image. Latest probes: NIM Super VL vision 503, NIM Super VL text 429, Nano Omni timed out, OpenRouter Super VL vision 503, Particle text 200, one Particle Kollab schema read validated, the next Particle schema read 429. `test_next_steps_blocking_paragraph_names_nim_super_vl_vision_as_503` failed red on the old confirming-run sentence. After the change, the blocking and confirming-run paragraphs name the current statuses. Worker suite: 596 passed, 1 skipped. API: 193. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Model routing evidence names current OpenRouter schema status (2026-12-29)

**Decision.** OpenRouter Super VL schema reads are HTTP 503. Particle validated one Kollab schema read; the next Particle schema read returned HTTP 429.

**Verified:** `docs/model-routing.md` still said OpenRouter Super VL and Particle-1 schema ok. Latest probes: OpenRouter Super VL schema 503, one Particle Kollab schema read validated, the next Particle schema read 429. `test_model_routing_evidence_does_not_claim_openrouter_schema_ok` failed red on the schema-ok row. After the change, the evidence table names the current OpenRouter statuses. Worker suite: 596 passed, 1 skipped. API: 194. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Next steps names NIM Super VL text as 200 (2026-12-29)

**Decision.** NIM Super VL text currently answers HTTP 200. A confirming Kollab run still waits until free vision schema reads stay up.

**Verified:** `docs/next-steps.md` still said NIM Super VL text is 429. Latest NIM text recheck with thinking off and max_tokens 256 returned HTTP 200 and `ready`. `test_next_steps_blocking_paragraph_names_nim_super_vl_vision_as_503` failed red on the old 429 sentence. After the change, the blocking and confirming-run paragraphs name NIM Super VL text as 200. Worker suite: 596 passed, 1 skipped. API: 194. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture map names STATE_MACHINE_ARN on the Lambdas and worker task (2026-12-29)

**Decision.** `STATE_MACHINE_ARN` is injected into the API Lambda, the worker Lambda, and the worker task. Application source still does not start the state machine.

**Verified:** `docs/architecture/ARCHITECTURE.md` still said `STATE_MACHINE_ARN` is injected into API/worker containers. `infra/cdk/quotient/stack.py` injects it on `api_fn`, `worker_fn`, and `worker_container`. `test_architecture_does_not_claim_state_machine_arn_is_injected_into_api_worker_containers` failed red on the containers sentence. After the change, the staging paragraph names the API Lambda, the worker Lambda, and the worker task. Latest free vision probes: NIM Super VL vision 503, Nano Omni timed out, NIM Super VL text 200, OpenRouter Super VL vision and schema 503, Particle schema 429 twice. Worker suite: 596 passed, 1 skipped. API: 195. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Next steps and model routing name current Particle schema reads as HTTP 429 (2026-12-29)

**Decision.** Current Particle Kollab frame schema reads returned HTTP 429. A confirming Kollab run still waits until schema reads stay up.

**Verified:** `docs/next-steps.md` still said Particle one schema read validated. `docs/model-routing.md` still said one Kollab schema read validated. Latest probes: NIM Super VL vision 503, Nano Omni timed out, NIM Super VL text 200, OpenRouter Super VL vision and schema 503, Particle schema 429 twice. The next-steps and model-routing tests failed red on the old validated-schema sentences. After the change, those docs name Particle schema HTTP 429. Worker suite: 596 passed, 1 skipped. API: 195. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Next steps and model routing name one validated Particle schema read and the next HTTP 429 (2026-12-29)

**Decision.** One Particle Kollab frame schema read validated. The next Particle schema read returned HTTP 429. A confirming Kollab run still waits until schema reads stay up.

**Verified:** `docs/next-steps.md` and `docs/model-routing.md` still said Particle schema HTTP 429 only. Latest probes: NIM Super VL vision 503, Nano Omni timed out, NIM Super VL text 200, OpenRouter Super VL vision and schema 503, one Particle Kollab schema read validated with `shown=True`, `kind=screen_share`, `people=3`, and the next Particle schema read 429. The next-steps and model-routing tests failed red on the 429-only sentences. After the change, those docs name the mixed Particle status. Worker suite: 596 passed, 1 skipped. API: 195. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Staging doc names the API Lambda in the idle paragraph (2026-12-29)

**Decision.** Idle staging sleeps at zero Lambda concurrency. There is no always-on API Lambda.

**Verified:** `docs/staging.md` still said there is no always-on API task. `test_staging_doc_does_not_claim_there_is_no_always_on_api_task` failed red on that sentence. After the change, the idle paragraph names the API Lambda. Worker suite: 596 passed, 1 skipped. API: 196. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Owner-blocked items stay listed until an owner decides (2026-12-29)

**Decision.** Claim-gated walkaway, staging Cognito and portal auth, the per-user upload quota, and CSP stay owner-blocked. They are recorded, not treated as silent product defects.

**Verified:** `docs/next-steps.md` had no dedicated Owner-blocked items section. `test_next_steps_and_ledger_name_owner_blocked_items` failed red on that missing heading. After the change, next-steps and this ledger name Claim-gated walkaway, staging Cognito, upload quota, and CSP. Latest free probes: NIM Super VL text and vision HTTP 429, Nano Omni timed out, OpenRouter Super VL vision and schema 503, Particle Kollab schema reads validated twice. A confirming NIM+Fish run stays blocked because NIM vision did not stay up. Worker suite: 596 passed, 1 skipped. API: 197. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture map names deployed staging and S3 JSON meeting rows (2026-12-29)

**Decision.** Staging is deployed as Lambda behind CloudFront. Meeting rows still stay in S3 `state/meetings.json`, not DynamoDB.

**Verified:** `docs/architecture/ARCHITECTURE.md` still had heading `Staging (partial)`. `test_architecture_staging_heading_names_deployed_staging_not_partial` failed red on that heading. After the change, the heading names deployed staging and keeps the S3 JSON versus DynamoDB gap explicit. Worker suite: 596 passed, 1 skipped. API: 198. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Cancel tests wait until the fake process has started (2026-12-29)

**Decision.** A cancelled probe, frame extract, or converter is timed only after the fake hung process has started. The product cancel path was not changed, because a kill defect was not reproduced.

**Verified:** `test_a_cancelled_converter_is_not_waited_out` failed once in a full worker suite with an empty outcome after `join(5)`. Isolated retries passed. Under CPU load, the fake converter process sometimes took about 4 seconds to appear. After the tests waited for a started marker, two full worker suites passed: 596 passed, 1 skipped. API: 198. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Next steps and model routing name two consecutive Particle schema reads (2026-12-29)

**Decision.** Two consecutive Particle Kollab frame schema reads validated. A confirming NIM+Fish run still waits until NIM-path schema reads stay up.

**Verified:** `docs/next-steps.md` and `docs/model-routing.md` still said one Particle schema read validated and the next HTTP 429. Latest probes: NIM Super VL text 200, NIM Super VL vision 503, Nano Omni timed out, OpenRouter Super VL vision 503, Particle schema validated twice with `shown=True` and `kind=ui`. The next-steps and model-routing tests failed red on the old mixed Particle sentences. After the change, those docs name the two validated Particle reads. Worker suite: 596 passed, 1 skipped. API: 198. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps name HEAD 757182c (2026-12-29)

**Decision.** The preservation ledger, G9, and the repository-state section name `757182c`. A baseline commit cannot contain its own hash, so the docs tests also accept that commit's parent after the update is committed.

**Verified:** Those docs still named `d09cd2a` and a dirty analysis tree. The preservation and next-steps tests failed red on missing `757182c`. Latest free probes: NIM Super VL text 200, NIM Super VL vision 503, Nano Omni timed out. A confirming NIM+Fish run stays blocked. Worker suite: 596 passed, 1 skipped. API: 198. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Remaining cancel tests wait until the fake process has started (2026-12-29)

**Decision.** Upload, window-cut, PCM, silence, and HTML-transcript cancel tests time the stop only after the fake hung process has started. The product cancel path was not changed.

**Verified:** Those five tests still slept 0.3s before cancel, the same race that emptied the converter outcome under load. After they waited for a started marker, the five tests passed, then the full worker suite passed: 596 passed, 1 skipped. API: 198. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Latest free probes: NIM Super VL text 200 after one 429, NIM Super VL vision 503 after one 429, Nano Omni timed out. A confirming NIM+Fish run stays blocked.

## Architecture and next steps name HEAD f5fa818, and goal journals are ignored (2026-12-29)

**Decision.** The preservation ledger, G9, and the repository-state section name `f5fa818`. `.goal-loop/` is gitignored so journals do not dirty the tree.

**Verified:** Those docs still named `757182c`. `.gitignore` did not ignore `.goal-loop/`. `test_architecture_and_next_steps_name_head_f5fa818` failed red on missing `f5fa818`. `test_goal_loop_journals_are_gitignored` failed red on the missing ignore line. After the change, those docs name `f5fa818`, and `git check-ignore` matches the journal folder. Latest free probes: NIM Super VL text 200, NIM Super VL vision 503, Nano Omni timed out. A confirming NIM+Fish run stays blocked. Worker suite: 596 passed, 1 skipped. API: 200. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps stop claiming committed docs and tests are dirty (2026-12-29)

**Decision.** After `97efd37`, the working tree is dirty only for the graph query stamp. Goal journals stay ignored. The preservation ledger, G9, and next-steps name `97efd37`.

**Verified:** Those docs still said the working tree was dirty for graphify outputs, docs, and tests. `test_architecture_and_next_steps_do_not_claim_committed_docs_and_tests_are_dirty` failed red on `docs, and tests`. After the change, those docs name the graph query stamp only. Latest free probes: NIM Super VL text 200, NIM Super VL vision 503, Nano Omni timed out. A confirming NIM+Fish run stays blocked. Worker suite: 596 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Frame reads turn thinking off to match the SLM plan (2026-12-29)

**Decision.** NIM frame reads send `thinking: False`, so Super VL turns thinking off the same way the SLM plan does. `reasoning_content` is not used as the answer: a live short-budget reply left content empty and put chain-of-thought in `reasoning_content`.

**Verified:** Frame `_request` omitted `thinking`, so NIM Super VL kept thinking on. `test_reader_skips_a_frame_it_cannot_read_and_counts_it` failed red on missing `thinking`. After the change, frame requests set `thinking` False, and `build_body` sends `enable_thinking` False. Latest free probes: NIM Super VL text 200, NIM Super VL vision 503 on keys 1–3 and 5–7 and 429 on key 4, Nano Omni timed out on all seven keys. A confirming NIM+Fish run stays blocked. Worker suite: 596 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps name HEAD b5eb242 and the graph query stamp (2026-12-29)

**Decision.** After `b5eb242`, the preservation ledger, G9, and next-steps name `b5eb242`. The working tree is dirty only for the graph query stamp. Goal journals stay ignored.

**Verified:** Those docs still named `98cca1e` and said the tree was dirty for frame thinking, docs, tests, and the stamp. The tightened dirty-wording test failed red on `docs, tests`. After the change, those docs name `b5eb242` and the graph query stamp only. Latest free probes: NIM Super VL text 200, NIM Super VL vision 503 or 429, Nano Omni timed out. A confirming NIM+Fish run stays blocked. Worker suite: 596 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps say the working tree is clean after 627c64b (2026-12-29)

**Decision.** After `627c64b`, porcelain was empty. The preservation ledger and next-steps say the working tree is clean and name `627c64b`. The preservation test reads the Dirty files row, not the HEAD commit message.

**Verified:** Those docs still said the working tree was dirty only for the graph query stamp. `test_architecture_and_next_steps_do_not_claim_committed_docs_and_tests_are_dirty` failed red on that dirty sentence while porcelain was empty. After the change, those docs say the working tree is clean. Latest free probes: NIM Super VL text 200, NIM Super VL vision 503 or 429, Nano Omni timed out. A confirming NIM+Fish run stays blocked. Worker suite: 596 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## OpenRouter honours thinking off with reasoning.enabled false (2026-12-29)

**Decision.** When the OpenRouter plan turns thinking off, the chat body sends `reasoning.enabled` false. When the plan turns thinking on, it sends `reasoning.enabled` true.

**Verified:** `build_chat_body` ignored OpenRouter thinking. A live OpenRouter Super VL call with max_tokens 32 and default reasoning returned HTTP 200, empty content, reasoning present, finish length. `test_openrouter_body_turns_reasoning_off_when_thinking_is_false` failed red on missing `reasoning`. After the change, the built body sends `reasoning.enabled` false, and a live Super VL call with that body returned content and no reasoning. Latest NIM probes: text 200, vision 503 or 429, Nano Omni timed out. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps name HEAD 5270c96 (2026-12-29)

**Decision.** After `5270c96`, the preservation ledger, G9, and next-steps name `5270c96`. The working tree is dirty for baseline docs. Goal journals stay ignored.

**Verified:** Those docs still named `627c64b`. The baseline docs tests failed red on missing `5270c96`. After the change, those docs name `5270c96`. Latest free probes: NIM Super VL text 200, NIM Super VL vision 429 on key 1 and 503 on keys 2–7, Nano Omni timed out on all seven keys. A confirming NIM+Fish run stays blocked. Live Kollab Overview, Insights, Transcript, Evidence, Downloads, and Settings still open. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps say the working tree is clean after 950758e (2026-12-29)

**Decision.** After `950758e`, porcelain was empty. The preservation ledger and next-steps say the working tree is clean and name `950758e`.

**Verified:** Those docs still said the working tree was dirty for baseline docs. `test_architecture_and_next_steps_do_not_claim_committed_docs_and_tests_are_dirty` failed red on that dirty sentence while porcelain was empty. After the change, those docs say the working tree is clean and name `950758e`. Latest free probes: NIM Super VL text 200, NIM Super VL vision 429 on key 1 and 503 on keys 2–7, Nano Omni timed out. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Next steps and model routing name NIM Super VL vision as 429 on key 1 and 503 on keys 2-7 (2026-12-29)

**Decision.** The blocking paragraph, confirming-run paragraph, and model-routing evidence name the latest Super VL vision result: HTTP 429 on key 1 and HTTP 503 on keys 2-7. Nano Omni vision still timed out.

**Verified:** Those docs still said NIM Super VL vision is 503. The next-steps and model-routing tests failed red on that 503-only wording. After the change, those docs name the mixed 429 and 503 result. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps say the working tree is clean after a6235da (2026-12-29)

**Decision.** After `a6235da`, porcelain was empty. The preservation ledger and next-steps say the working tree is clean and name `a6235da`.

**Verified:** Those docs still said the working tree was dirty for vision-status docs and tests. `test_architecture_and_next_steps_do_not_claim_committed_docs_and_tests_are_dirty` failed red on that dirty sentence while porcelain was empty. After the change, those docs say the working tree is clean and name `a6235da`. Latest free probes: NIM Super VL text 200, NIM Super VL vision 429 on key 1 and 503 on keys 2-7, Nano Omni timed out. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Model routing names Nano Omni schema as timed out (2026-12-29)

**Decision.** The model-routing evidence table names the latest Nano Omni Kollab schema result: timed out on all seven keys. The 28 December text schema ok is no longer the current Nano Omni row.

**Verified:** `docs/model-routing.md` still said Nano Omni schema ok. A live Kollab schema probe timed out on all seven NIM keys. `test_model_routing_evidence_does_not_claim_openrouter_schema_ok` failed red on the schema ok row. After the change, the evidence table names the timeout. OpenRouter Super VL vision stayed 503 on all seven keys. Particle schema validated twice. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps say the working tree is clean after 94cd32c (2026-12-29)

**Decision.** After `94cd32c`, porcelain was empty. The preservation ledger and next-steps say the working tree is clean and name `94cd32c`.

**Verified:** Those docs still said the working tree was dirty for Nano Omni schema docs and tests. `test_architecture_and_next_steps_do_not_claim_committed_docs_and_tests_are_dirty` failed red on that dirty sentence while porcelain was empty. After the change, those docs say the working tree is clean and name `94cd32c`. Latest free probes: NIM Super VL text 200, NIM Super VL vision 429 on key 1 and 503 on keys 2-7, Nano Omni schema timed out, OpenRouter Super VL vision 503, Particle schema validated twice. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Next steps and model routing name NIM Super VL vision as 429 on keys 1-4 and 503 on keys 5-7 (2026-12-29)

**Decision.** The blocking paragraph, confirming-run paragraph, and model-routing evidence name the latest Super VL vision result: HTTP 429 on keys 1-4 and HTTP 503 on keys 5-7. Nano Omni schema still timed out.

**Verified:** Those docs still said NIM Super VL vision is 429 on key 1 and 503 on keys 2-7. The next-steps and model-routing tests failed red on that older key split. After the change, those docs name the latest mixed result. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps say the working tree is clean after 5ca4ff1 (2026-12-29)

**Decision.** After `5ca4ff1`, porcelain was empty. The preservation ledger and next-steps say the working tree is clean and name `5ca4ff1`.

**Verified:** Those docs still said the working tree was dirty for vision-status docs and tests. `test_architecture_and_next_steps_do_not_claim_committed_docs_and_tests_are_dirty` failed red on that dirty sentence while porcelain was empty. After the change, those docs say the working tree is clean and name `5ca4ff1`. Latest free probes: NIM Super VL text 200, NIM Super VL vision 429 on keys 1-4 and 503 on keys 5-7, Nano Omni schema timed out, OpenRouter Super VL vision 503, Particle schema validated twice. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Next steps and model routing name NIM Super VL vision as 429 on keys 1-3 and 503 on keys 4-7 (2026-12-29)

**Decision.** The blocking paragraph, confirming-run paragraph, and model-routing evidence name the latest Super VL vision result: HTTP 429 on keys 1-3 and HTTP 503 on keys 4-7. Nano Omni schema still did not validate.

**Verified:** Those docs still said NIM Super VL vision is 429 on keys 1-4 and 503 on keys 5-7. The next-steps and model-routing tests failed red on that older key split. After the change, those docs name the latest mixed result. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps say the working tree is clean after ea5de09 (2026-12-29)

**Decision.** After `ea5de09`, porcelain was empty. The preservation ledger and next-steps say the working tree is clean and name `ea5de09`.

**Verified:** Those docs still said the working tree was dirty for vision-status docs and tests. `test_architecture_and_next_steps_do_not_claim_committed_docs_and_tests_are_dirty` failed red on that dirty sentence while porcelain was empty. After the change, those docs say the working tree is clean and name `ea5de09`. Latest free probes: NIM Super VL text 200, NIM Super VL vision 429 on keys 1-3 and 503 on keys 4-7, Nano Omni schema timed out, OpenRouter Super VL vision 503, Particle schema validated twice. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Next steps names Nano Omni schema as timed out (2026-12-29)

**Decision.** The blocking and confirming-run paragraphs name the latest Nano Omni Kollab schema result: timed out. The older vision-timeout sentence is gone.

**Verified:** Those paragraphs still said Nano Omni vision timed out. `test_next_steps_blocking_paragraph_names_nim_super_vl_vision_as_503` failed red on that vision-timeout sentence. After the change, those paragraphs name the schema timeout. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps say the working tree is clean after 5070f90 (2026-12-29)

**Decision.** After `5070f90`, porcelain was empty. The preservation ledger and next-steps say the working tree is clean and name `5070f90`.

**Verified:** Those docs still said the working tree was dirty for Nano Omni schema docs and tests. `test_architecture_and_next_steps_do_not_claim_committed_docs_and_tests_are_dirty` failed red on that dirty sentence while porcelain was empty. After the change, those docs say the working tree is clean and name `5070f90`. Latest free probes: NIM Super VL text 200, NIM Super VL vision 429 on keys 1-3 and 503 on keys 4-7, Nano Omni schema timed out, OpenRouter Super VL vision 503, Particle schema validated twice. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Next steps and model routing name Nano Omni schema timeout and key-5 connect failure (2026-12-29)

**Decision.** The blocking paragraph, confirming-run paragraph, and model-routing evidence name the latest Nano Omni Kollab schema result: timed out on keys 1-4 and 6-7, and failed to connect on key 5.

**Verified:** Those docs still said Nano Omni schema timed out with no key-5 connect failure. The next-steps and model-routing tests failed red on that timeout-only wording. After the change, those docs name the mixed result. OpenRouter Super VL vision stayed 503 on all seven keys. Particle schema validated twice. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps say the working tree is clean after f94063c (2026-12-29)

**Decision.** After `f94063c`, porcelain was empty. The preservation ledger and next-steps say the working tree is clean and name `f94063c`.

**Verified:** Those docs still said the working tree was dirty for Nano Omni schema docs and tests. `test_architecture_and_next_steps_do_not_claim_committed_docs_and_tests_are_dirty` failed red on that dirty sentence while porcelain was empty. After the change, those docs say the working tree is clean and name `f94063c`. Latest free probes: NIM Super VL text 200, NIM Super VL vision 429 on keys 1-3 and 503 on keys 4-7, Nano Omni schema timed out on keys 1-4 and 6-7 and failed to connect on key 5, OpenRouter Super VL vision 503, Particle schema validated twice. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 201. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## submit_meeting no longer offers Bedrock or Sonic (2026-12-29)

**Decision.** `tools/list` and up-front submit validation name only NIM, Groq, OpenRouter, Fish Audio, and ElevenLabs. Bedrock and Sonic stay listed in Settings as unavailable. A stored meeting can still project a recorded AWS provider.

**Verified:** `tools/list` still enumerated `bedrock` and `sonic`. A live-style submit with `model_provider: bedrock` started a task. `test_initialize_and_tools_list_shape`, `test_bedrock_and_sonic_are_rejected_up_front`, and `test_model_routing_does_not_offer_bedrock_or_sonic_on_submit_meeting` failed red on those AWS values. After the change, the schema names only the free families, a Bedrock submit is refused before a task exists, and model-routing names the same free families. Live tools/list matched. Kollab Overview still shows Needs a check, 1 h 21 min, and 3 speakers. Worker suite: 597 passed, 1 skipped. API: 203. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps say the working tree is clean after 6e3b746 (2026-12-29)

**Decision.** After `6e3b746`, porcelain was empty. The preservation ledger and next-steps say the working tree is clean and name `6e3b746`.

**Verified:** Those docs still said the working tree was dirty for the submit_meeting schema, docs, and tests. `test_architecture_and_next_steps_do_not_claim_committed_docs_and_tests_are_dirty` failed red on that dirty sentence while porcelain was empty. After the change, those docs say the working tree is clean and name `6e3b746`. Live tools/list still names only the free families. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 203. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Benchmark harness initializes MCP with 2025-11-25 (2026-12-29)

**Decision.** `scripts/bench_meeting.py` offers `2025-11-25` on initialize and falls back to that revision if the protocol header is missing. The older `2025-03-26` initialize stays only in the compatibility probe.

**Verified:** The harness still initialized with `2025-03-26`. `test_bench_meeting_initializes_mcp_with_the_current_protocol` failed red on that older revision. After the change, the harness names `2025-11-25`. A live initialize with that revision negotiated `2025-11-25`. No confirming analysis was started. Worker suite: 597 passed, 1 skipped. API: 204. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps say the working tree is clean after a45a41e (2026-12-29)

**Decision.** After `a45a41e`, porcelain was empty. The preservation ledger and next-steps say the working tree is clean and name `a45a41e`.

**Verified:** Those docs still said the working tree was dirty for the benchmark protocol, docs, and tests. `test_architecture_and_next_steps_do_not_claim_committed_docs_and_tests_are_dirty` failed red on that dirty sentence while porcelain was empty. After the change, those docs say the working tree is clean and name `a45a41e`. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 204. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean.

## Architecture and next steps name HEAD dcbcb62 (2026-12-29)

**Decision.** After `dcbcb62`, porcelain was empty. The preservation ledger, architecture intro, gaps, and next-steps name `dcbcb62` and say the working tree is clean.

**Verified:** Those docs still named `a45a41e`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `a45a41e` is neither HEAD nor parent. After the change, those docs name `dcbcb62`. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 205. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 75 passed.

## Next steps and model routing name the latest Super VL vision and Nano Omni schema probe (2026-12-29)

**Decision.** The blocking paragraph, confirming-run paragraph, and model-routing evidence name the latest NIM probe: Super VL text HTTP 200, Super VL vision HTTP 429 on keys 1-2 and 6 and HTTP 503 on keys 3-5 and 7, and Nano Omni schema timed out on keys 1-7.

**Verified:** Those docs still named Super VL vision as 429 on keys 1-3 and 503 on keys 4-7, and Nano Omni as timed out on keys 1-4 and 6-7 with a key-5 connect failure. The next-steps and model-routing tests failed red on that older wording. After the change, those docs name the latest probe. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 205. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 75 passed.

## Architecture and next steps name HEAD 1a8420f (2026-12-29)

**Decision.** After `1a8420f`, porcelain was empty. The preservation ledger, architecture intro, gaps, and next-steps name `1a8420f` and say the working tree is clean.

**Verified:** Those docs still named `dcbcb62`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `dcbcb62` is neither HEAD nor parent. After the change, those docs name `1a8420f`. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 205. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 75 passed.

## Model routing names the latest Groq key results (2026-12-29)

**Decision.** The Groq evidence row names the latest probe: `openai/gpt-oss-20b` keys 3 and 7 daily rate limited, `openai/gpt-oss-120b` keys 3 and 7 schema ok, and keys 1-2 and 4-6 restricted.

**Verified:** The evidence row still said keys 3 schema ok and keys 1-2 restricted. `test_model_routing_evidence_does_not_claim_openrouter_schema_ok` failed red on that older wording. After the change, the row names the latest key results. Live Kollab Overview still shows Needs a check, 1 h 21 min, and 3 speakers. Settings still has NVIDIA NIM and Fish Audio checked, with Bedrock and Sonic disabled. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 205. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 75 passed.

## Architecture and next steps name HEAD f40d383 (2026-12-29)

**Decision.** After `f40d383`, porcelain was empty. The preservation ledger, architecture intro, gaps, and next-steps name `f40d383` and say the working tree is clean.

**Verified:** Those docs still named `1a8420f`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `1a8420f` is neither HEAD nor parent. After the change, those docs name `f40d383`. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 205. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 75 passed.

## API.md names NIM and Fish as the public job defaults (2026-12-29)

**Decision.** The HTTP partner contract says public jobs use the server default text and speech families: NVIDIA NIM and Fish Audio, unless Settings changed those defaults. AWS Bedrock and Amazon Sonic are not offered. `/v1` still does not accept `model_provider`.

**Verified:** `API.md` never named those families. `test_api_contract_names_nim_and_fish_as_the_public_job_defaults` failed red because `NVIDIA NIM` was absent. After the change, the contract names the defaults and says Bedrock and Sonic are not offered. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Architecture and next steps name HEAD 4628839 (2026-12-29)

**Decision.** After the API.md defaults commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `4628839`. The working tree is clean.

**Verified:** Those docs still named `f40d383`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `f40d383` is neither HEAD nor parent. After the change, those docs name `4628839`. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Model routing names GLM schema as HTTP 429 (2026-12-29)

**Decision.** The GLM evidence row names the latest schema probe: HTTP 429 on keys 1-7. GLM stays the last fallback in the plan.

**Verified:** The evidence row still said `schema ok, slower`. Two schema probes returned HTTP 429 on NIM keys 1-7. `test_model_routing_evidence_does_not_claim_openrouter_schema_ok` failed red on the older wording. After the change, the row names the 429 result. Inkling and Laguna schema still validated on key 1. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Architecture and next steps name HEAD cd2b609 (2026-12-29)

**Decision.** After the GLM evidence commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `cd2b609`. The working tree is clean.

**Verified:** Those docs still named `4628839`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `4628839` is neither HEAD nor parent. After the change, those docs name `cd2b609`. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## provider.py names Particle as the OpenRouter long-reasoning model (2026-12-29)

**Decision.** The provider header says OpenRouter uses Super VL for the fast role, with Particle-1 as the fallback, and Particle-1 for long reasoning, with Super VL as the long-reasoning fallback.

**Verified:** The header still said Particle-1 was the long-reasoning fallback. `test_groq_and_openrouter_plans_use_the_probed_models` failed red on that sentence. After the change, the header names the LLM plan. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Architecture and next steps name HEAD 7b85c26 (2026-12-29)

**Decision.** After the provider comment commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `7b85c26`. The working tree is clean.

**Verified:** Those docs still named `cd2b609`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `cd2b609` is neither HEAD nor parent. After the change, those docs name `7b85c26`. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Settings names GLM schema as HTTP 429 (2026-12-29)

**Decision.** The GLM catalogue note says last fallback, and that the latest schema probe returned HTTP 429 on keys 1-7. GLM stays in the plan.

**Verified:** Settings still showed `Reliable fallback with a long context.` `test_model_options_lists_both_providers_and_the_proven_models` failed red on that note. After the change, the catalogue names the 429 result. Live Settings shows `Last fallback. Latest schema probe HTTP 429 on keys 1-7.` NVIDIA NIM and Fish Audio stay checked, with Bedrock and Sonic disabled. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Architecture and next steps name HEAD 78fda41 (2026-12-29)

**Decision.** After the GLM Settings note commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `78fda41`. The working tree is clean.

**Verified:** Those docs still named `7b85c26`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `7b85c26` is neither HEAD nor parent. After the change, those docs name `78fda41`. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Next steps and model routing name the latest Super VL probe (2026-12-29)

**Decision.** The blocking paragraph, confirming-run paragraph, and model-routing evidence name the latest Super VL probe: text HTTP 200 on key 5 and 429 on keys 1-4 and 6-7, and vision HTTP 429 on keys 1-3 and 5-7 and 503 on key 4. Nano Omni schema still timed out on keys 1-7. OpenRouter Super VL vision stayed 503. Particle schema validated twice.

**Verified:** Those docs still named text HTTP 200 and vision 429 on keys 1-2 and 6 and 503 on keys 3-5 and 7. The next-steps and model-routing tests failed red on that older wording. After the change, those docs name the latest key results. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Architecture and next steps name HEAD 864d138 (2026-12-29)

**Decision.** After the Super VL probe commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `864d138`. The working tree is clean.

**Verified:** Those docs still named `78fda41`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `78fda41` is neither HEAD nor parent. After the change, those docs name `864d138`. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Settings names OpenRouter Super VL vision as HTTP 503 (2026-12-29)

**Decision.** Settings no longer calls OpenRouter Super VL a vision route. The catalogue note names the latest vision probe: HTTP 503 on keys 1-7.

**Verified:** The catalogue still said `Free OpenRouter route with vision.` `test_model_options_lists_both_providers_and_the_proven_models` failed red on that note. After the change, Settings shows `Latest vision probe HTTP 503 on keys 1-7.` NIM and Fish were restored after the live check. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Architecture and next steps name HEAD cdfb9f5 (2026-12-29)

**Decision.** After the OpenRouter Settings note commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `cdfb9f5`. The working tree is clean.

**Verified:** Those docs still named `864d138`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `864d138` is neither HEAD nor parent. After the change, those docs name `cdfb9f5`. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## OpenRouter transport header names the latest vision HTTP 503 (2026-12-29)

**Decision.** The OpenRouter transport header no longer claims Super VL can read images. It names the latest vision probe HTTP 503 on keys 1-7 and the Particle frame fallback.

**Verified:** The header still said Super VL passed the schema probe and can read images. `test_groq_and_openrouter_plans_use_the_probed_models` failed red on that sentence. After the change, the header names HTTP 503 on keys 1-7 and Particle. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Architecture and next steps name HEAD 7293a8f (2026-12-29)

**Decision.** After the OpenRouter header commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `7293a8f`. The working tree is clean.

**Verified:** Those docs still named `cdfb9f5`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `cdfb9f5` is neither HEAD nor parent. After the change, those docs name `7293a8f`. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Next steps and model routing name the latest Super VL, Nano Omni, and GLM probes (2026-12-29)

**Decision.** The blocking paragraph, confirming-run paragraph, and model-routing evidence name the latest probes: Super VL text HTTP 200 on keys 1-2 and 4-7 and 429 on key 3; Super VL vision HTTP 429 on keys 2, 3, and 5 and 503 on keys 1, 4, 6, and 7; two consecutive Nano Omni schema reads validated on keys 1-7; Nano Omni vision timed out on keys 1-7; GLM HTTP 429 on keys 1-6 and key 7 HTTP 200 without a validated schema.

**Verified:** Those docs still named the older Super VL key splits, Nano Omni schema timeout, and GLM 429 on keys 1-7. The next-steps and model-routing tests failed red on that older wording. After the change, those docs name the latest results. A confirming NIM+Fish run stays blocked because no free vision model read a Kollab frame. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Architecture and next steps name HEAD 3bde812 (2026-12-29)

**Decision.** After the latest probe wording commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `3bde812`. The working tree is clean.

**Verified:** Those docs still named `7293a8f`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `7293a8f` is neither HEAD nor parent. After the change, those docs name `3bde812`. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Settings names the latest GLM key 7 result (2026-12-29)

**Decision.** The GLM catalogue note names the latest schema probe: HTTP 429 on keys 1-6, and key 7 HTTP 200 without a validated schema. GLM stays the last fallback in the plan.

**Verified:** Settings still showed `Last fallback. Latest schema probe HTTP 429 on keys 1-7.` `test_model_options_lists_both_providers_and_the_proven_models` failed red on that note. After the change, the catalogue names the latest key result. Live Settings shows `Last fallback. Latest schema probe HTTP 429 on keys 1-6; key 7 HTTP 200 without a validated schema.` NVIDIA NIM and Fish Audio stay checked, with Bedrock and Sonic disabled. Super VL was restored after the live check. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Architecture and next steps name HEAD 26581d2 (2026-12-29)

**Decision.** After the GLM Settings note commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `26581d2`. The working tree is clean.

**Verified:** Those docs still named `3bde812`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `3bde812` is neither HEAD nor parent. After the change, those docs name `26581d2`. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Next steps waits for NIM-path vision schema reads (2026-12-29)

**Decision.** The blocking and confirming-run paragraphs no longer wait until schema reads stay up. Two consecutive Particle Kollab frame schema reads already validated. The locked confirming submit is NIM plus Fish, so those paragraphs wait until NIM-path vision schema reads stay up.

**Verified:** Those paragraphs still said `until schema reads stay up`. `test_next_steps_does_not_claim_particle_can_read_frames_while_vision_is_down` and `test_next_steps_blocking_paragraph_names_nim_super_vl_vision_as_503` failed red on that sentence. After the change, those paragraphs wait until NIM-path vision schema reads stay up. NIM Super VL vision is still 429 on keys 2, 3, and 5 and 503 on keys 1, 4, 6, and 7. Nano Omni vision still timed out on keys 1-7. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Architecture and next steps name HEAD 72920b7 (2026-12-29)

**Decision.** After the confirming-run wording commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `72920b7`. The working tree is clean.

**Verified:** Those docs still named `26581d2`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `26581d2` is neither HEAD nor parent. After the change, those docs name `72920b7`. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 206. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 76 passed.

## Ingest comments name OpenRouter Super VL vision as HTTP 503 (2026-12-29)

**Decision.** The ingest comment no longer calls OpenRouter Super VL a free vision model. It names the latest vision probe HTTP 503 and the Particle frame fallback. Groq still reads frames on NIM.

**Verified:** The ingest comment still said `NIM Super VL and OpenRouter Super VL are the free vision models`. `test_ingest_comments_do_not_call_openrouter_super_vl_a_working_vision_model` failed red on that sentence. After the change, the comment names HTTP 503 and Particle. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD bc1effd (2026-12-29)

**Decision.** After the ingest comment commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `bc1effd`. The working tree is clean.

**Verified:** Those docs still named `72920b7`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `72920b7` is neither HEAD nor parent. After the change, those docs name `bc1effd`. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Next steps and model routing name the latest Super VL text and vision probes (2026-12-29)

**Decision.** The blocking paragraph, confirming-run paragraph, and model-routing evidence name the latest probes: Super VL text HTTP 200 on keys 2-7 and 429 on key 1; Super VL vision HTTP 429 on keys 5 and 6 and 503 on keys 1, 2, 3, 4, and 7. Nano Omni schema still validated twice, Nano Omni vision still timed out, OpenRouter Super VL vision is still 503, and Particle schema still validated twice. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up.

**Verified:** Those paragraphs still named Super VL vision as 429 on keys 2, 3, and 5 and 503 on keys 1, 4, 6, and 7, and Super VL text as 200 on keys 1-2 and 4-7 and 429 on key 3. `test_next_steps_blocking_paragraph_names_nim_super_vl_vision_as_503` and `test_model_routing_evidence_does_not_claim_openrouter_schema_ok` failed red on those older splits. After the change, those docs name the latest key results. Live Kollab Overview, Insights, Evidence, Transcript, Downloads, and Settings still open. NVIDIA NIM and Fish Audio stay checked. Super VL was restored after the Settings check. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD 72e2e68 (2026-12-29)

**Decision.** After the Super VL probe wording commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `72e2e68`. The working tree is clean.

**Verified:** Those docs still named `bc1effd`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `bc1effd` is neither HEAD nor parent. After the change, those docs name `72e2e68`. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Preservation dirty-row test reads the Dirty files value (2026-12-29)

**Decision.** The preservation test no longer searches the whole Dirty files row for `dirty`. The row label already contains that word, so a clean value could not fail. The test now reads the value cell and requires that cell to say dirty when a non-baseline file is dirty.

**Verified:** A whole-row search stayed true on `working tree is clean`. With a temporary non-baseline file present, the tightened `test_architecture_preservation_ledger_names_the_current_git_baseline` failed red on `working tree is clean`. After the probe file was removed, the docs suite passed. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD 166d687 (2026-12-29)

**Decision.** After the dirty-row test commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `166d687`. The working tree is clean.

**Verified:** Those docs still named `72e2e68`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `72e2e68` is neither HEAD nor parent. After the change, those docs name `166d687`. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## MCP submit_meeting names only the free families (2026-12-29)

**Decision.** The partner contract `MCP.md` names `model_provider` (`nim`, `groq`, or `openrouter`), `speech_provider` (`fish` or `elevenlabs`), and `model_overrides` on `submit_meeting`. Bedrock and Sonic stay off that table.

**Verified:** The `submit_meeting` argument table omitted those fields. `test_mcp_submit_meeting_names_only_the_free_families` failed red because `model_provider` was absent. After the change, the table names only the free families. A confirming NIM+Fish run stays blocked until schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 205. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 75 passed.

## Settings names the latest NIM Super VL vision probe (2026-12-29)

**Decision.** The NIM Super VL catalogue note keeps Super VL as the primary and names the latest vision probe: HTTP 429 on keys 5 and 6 and 503 on keys 1, 2, 3, 4, and 7. The Picture model pin still names Super VL, because that remains the first picture model.

**Verified:** The catalogue note still said `Primary after the 28 December 2026 probe.` `test_model_options_lists_both_providers_and_the_proven_models` failed red on the missing vision sentence. After the change, live Settings shows `Primary after the 28 December 2026 probe. Latest vision probe HTTP 429 on keys 5 and 6 and 503 on keys 1, 2, 3, 4, and 7.` NVIDIA NIM and Fish Audio stay checked. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD 98c234f (2026-12-29)

**Decision.** After the Super VL Settings note commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `98c234f`. The working tree is clean.

**Verified:** Those docs still named `166d687`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `166d687` is neither HEAD nor parent. After the change, those docs name `98c234f`. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Settings names the latest Nano Omni schema and vision probes (2026-12-29)

**Decision.** The Nano Omni catalogue note keeps Nano Omni as a fallback and names the latest probes: two consecutive schema reads validated on keys 1-7, and vision timed out on keys 1-7. The Picture model pin still names Super VL, because that remains the first picture model.

**Verified:** The catalogue note still said `Small context. Use as a fallback.` `test_model_options_lists_both_providers_and_the_proven_models` failed red on the missing schema sentence. After the change, live Settings shows `Small context. Use as a fallback. Latest schema probe: two consecutive schema reads validated on keys 1-7. Latest vision timed out on keys 1-7.` NVIDIA NIM and Fish Audio stay checked. Super VL was restored as the Fast passes model. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD 4ce970f (2026-12-29)

**Decision.** After the Nano Omni Settings note commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `4ce970f`. The working tree is clean.

**Verified:** Those docs still named `98c234f`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `98c234f` is neither HEAD nor parent. After the change, those docs name `4ce970f`. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Settings names the latest Groq key restriction and rate-limit results (2026-12-29)

**Decision.** The Groq catalogue notes keep the role sentences and name the latest probes: 20b keys 3 and 7 daily rate limited; 120b keys 3 and 7 schema ok; keys 1-2 and 4-6 restricted.

**Verified:** The catalogue notes still said `Fast Groq passes.` and `Stronger Groq reasoning.` `test_model_options_lists_both_providers_and_the_proven_models` failed red on the missing restriction sentence. After the change, live Settings shows `Fast Groq passes. Latest schema probe: keys 1-2 and 4-6 restricted; keys 3 and 7 daily rate limited.` and `Stronger Groq reasoning. Latest schema probe: keys 1-2 and 4-6 restricted; keys 3 and 7 schema ok.` NVIDIA NIM and Fish Audio were restored after the check. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD b0ac667 (2026-12-29)

**Decision.** After the Groq Settings notes commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `b0ac667`. The working tree is clean.

**Verified:** Those docs still named `4ce970f`. `test_architecture_preservation_ledger_names_the_current_git_baseline`, `test_next_steps_does_not_claim_the_october_branch_is_unpushed`, and `test_architecture_and_next_steps_name_head_f5fa818` failed red because `4ce970f` is neither HEAD nor parent. After the change, those docs name `b0ac667`. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Settings names the latest Particle schema reads (2026-12-29)

**Decision.** The Particle catalogue note keeps Particle as the OpenRouter fallback and names the latest probes: two consecutive Kollab schema reads validated.

**Verified:** The catalogue note still said `Quality fallback; may rate-limit.` `test_model_options_lists_both_providers_and_the_proven_models` failed red on the missing schema sentence. After the change, live Settings shows `Quality fallback; may rate-limit. Latest schema probe: two consecutive Kollab schema reads validated.` NVIDIA NIM and Fish Audio were restored after the check. A confirming NIM+Fish run stays blocked. Latest vision recheck: NIM Super VL vision HTTP 429 on key 3 and 503 on keys 1, 2, 4, 5, 6, and 7; Nano Omni vision timed out on keys 1-7; OpenRouter Super VL vision HTTP 503 on keys 1-7. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Next steps and Settings name the latest Super VL vision key split (2026-12-29)

**Decision.** Settings, the blocking paragraph, the confirming-run paragraph, and model-routing evidence name the latest Super VL vision probe: HTTP 429 on key 3 and 503 on keys 1, 2, 4, 5, 6, and 7. Super VL text stays HTTP 200 on keys 2-7 and 429 on key 1.

**Verified:** Those docs still named HTTP 429 on keys 5 and 6 and 503 on keys 1, 2, 3, 4, and 7. The next-steps, model-routing, and catalogue tests failed red on that older split. After the change, live Settings shows `Primary after the 28 December 2026 probe. Latest vision probe HTTP 429 on key 3 and 503 on keys 1, 2, 4, 5, 6, and 7.` NVIDIA NIM and Fish Audio stay checked. Super VL text is still HTTP 200 on keys 2-7 and 429 on key 1. Nano Omni vision still timed out on keys 1-7. OpenRouter Super VL vision is still HTTP 503 on keys 1-7. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD c5a17bf (2026-12-29)

**Decision.** After the Super VL vision split commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `c5a17bf`. The working tree is clean.

**Verified:** Those docs still named `49944df`. The dirty-wording test failed red because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `c5a17bf` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Settings names the latest Inkling and Laguna schema reads (2026-12-29)

**Decision.** The Inkling and Laguna catalogue notes keep those models as fallbacks and name the latest probes: schema ok on keys 1-7.

**Verified:** The Inkling note still said `Long-context fallback that passed the schema probe.` The Laguna note still said `Fastest, fewer claims per pass.` `test_model_options_lists_both_providers_and_the_proven_models` failed red on the missing schema sentence. After the change, live Settings shows `Long-context fallback. Latest schema probe: schema ok on keys 1-7.` and `Fastest, fewer claims per pass. Latest schema probe: schema ok on keys 1-7.` NVIDIA NIM, Fish Audio, and Super VL were restored after the check. Live Kollab Overview, Insights, Evidence, Transcript, Downloads, and Settings still open. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD 38cf5fb (2026-12-29)

**Decision.** After the Inkling and Laguna Settings notes commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `38cf5fb`. The working tree is clean.

**Verified:** Those docs still named `c5a17bf`. Four baseline tests failed red because `c5a17bf` is neither HEAD nor parent, and because porcelain was empty while those docs still said the tree was dirty. After the change, those docs name `38cf5fb` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Next steps and Settings name NIM Super VL vision as HTTP 503 on keys 1-7 (2026-12-29)

**Decision.** Settings, the blocking paragraph, the confirming-run paragraph, and model-routing evidence name the latest Super VL vision probe: HTTP 503 on keys 1-7. Super VL text stays HTTP 200 on keys 2-7 and 429 on key 1.

**Verified:** Those docs still named HTTP 429 on key 3 and 503 on keys 1, 2, 4, 5, 6, and 7. The next-steps, model-routing, and catalogue tests failed red on that older split. After the change, live Settings shows `Primary after the 28 December 2026 probe. Latest vision probe HTTP 503 on keys 1-7.` NVIDIA NIM and Fish Audio stay checked. Nano Omni vision still timed out on keys 1-7. OpenRouter Super VL vision is still HTTP 503 on keys 1-7. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD e2c14b6 (2026-12-29)

**Decision.** After the Super VL vision 503 commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `e2c14b6`. The working tree is clean.

**Verified:** Those docs still named `38cf5fb`. Four baseline tests failed red because `38cf5fb` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `e2c14b6` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Settings names the latest Groq 20b key 3 schema result (2026-12-29)

**Decision.** The Groq 20b catalogue note keeps the fast-pass role and names the latest probe: keys 1-2 and 4-6 restricted, key 3 schema ok, and key 7 daily rate limited. Groq 120b stays schema ok on keys 3 and 7.

**Verified:** The 20b note still said keys 3 and 7 daily rate limited. The catalogue and model-routing tests failed red on that older sentence. After the change, Settings names key 3 schema ok and key 7 daily rate limited. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD 1bc406f (2026-12-29)

**Decision.** After the Groq 20b note commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `1bc406f`. The working tree is clean.

**Verified:** Those docs still named `e2c14b6` and still said docs and tests were dirty. Two baseline tests failed red because `e2c14b6` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `1bc406f` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Settings names the latest Inkling schema result (2026-12-29)

**Decision.** The Inkling catalogue note keeps the long-context fallback role and names the latest probe: schema ok on keys 1-3 and 6-7, and HTTP 503 on keys 4 and 5. Laguna stays schema ok on keys 1-7.

**Verified:** The Inkling note still said schema ok on keys 1-7. The catalogue and model-routing tests failed red on that older sentence. After the change, Settings names the mixed Inkling result. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD 0c561e5 (2026-12-29)

**Decision.** After the Inkling note commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `0c561e5`. The working tree is clean.

**Verified:** Those docs still named `1bc406f` and still said docs and tests were dirty. Two baseline tests failed red because `1bc406f` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `0c561e5` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Next steps and model routing name NIM Super VL text as HTTP 200 on keys 1-7 (2026-12-29)

**Decision.** The blocking paragraph, confirming-run paragraph, and model-routing evidence name the latest Super VL text probe: HTTP 200 on keys 1-7. Super VL vision stays HTTP 503 on keys 1-7.

**Verified:** Those docs still named text HTTP 200 on keys 2-7 and 429 on key 1. The next-steps and model-routing tests failed red on that older split. After the change, those docs name HTTP 200 on keys 1-7. A confirming NIM+Fish run stays blocked because NIM-path vision did not stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD bf18b4c (2026-12-29)

**Decision.** After the Super VL text wording commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `bf18b4c`. The working tree is clean.

**Verified:** Those docs still named `0c561e5` and still said docs and tests were dirty. Two baseline tests failed red because `0c561e5` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `bf18b4c` and say the working tree is clean. Latest Super VL vision recheck returned HTTP 503 on keys 1-7. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Settings names the latest Inkling schema reads (2026-12-29)

**Decision.** The Inkling catalogue note keeps the long-context fallback role and names the latest probe: schema ok on keys 1-7. Laguna stays schema ok on keys 1-7.

**Verified:** The Inkling note still said schema ok on keys 1-3 and 6-7 and HTTP 503 on keys 4 and 5. The catalogue and model-routing tests failed red on that older split. After the change, Settings names schema ok on keys 1-7. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD c7b7e68 (2026-12-29)

**Decision.** After the Inkling note commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `c7b7e68`. The working tree is clean.

**Verified:** Those docs still named `bf18b4c` and still said docs and tests were dirty. Two baseline tests failed red because `bf18b4c` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `c7b7e68` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Settings names the latest GLM key 7 schema result (2026-12-29)

**Decision.** The GLM catalogue note keeps the last-fallback role and names the latest probe: HTTP 429 on keys 1-6, and key 7 schema ok.

**Verified:** The GLM note still said key 7 HTTP 200 without a validated schema. The catalogue and model-routing tests failed red on that older sentence. After the change, Settings names key 7 schema ok. Live Settings shows `Last fallback. Latest schema probe HTTP 429 on keys 1-6; key 7 schema ok.` NVIDIA NIM and Fish Audio stay checked, with Bedrock and Sonic disabled. Super VL was restored after the live check. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD 056b3b4 (2026-12-29)

**Decision.** After the GLM Settings note commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `056b3b4`. The working tree is clean.

**Verified:** Those docs still named `c7b7e68` and still said docs and tests were dirty. Three baseline tests failed red because `c7b7e68` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `056b3b4` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Settings names the latest Groq 20b and GLM schema results (2026-12-29)

**Decision.** The Groq 20b catalogue note keeps the fast-pass role and names the latest probe: keys 1-2 and 4-6 restricted, and keys 3 and 7 daily rate limited. Groq 120b stays schema ok on keys 3 and 7. The GLM catalogue note keeps the last-fallback role and names the latest probe: HTTP 429 on keys 1-6, and key 7 HTTP 200 without a validated schema.

**Verified:** The 20b note still said key 3 schema ok, and the GLM note still said key 7 schema ok. The catalogue and model-routing tests failed red on those older sentences. After the change, Settings names keys 3 and 7 daily rate limited, and GLM key 7 HTTP 200 without a validated schema. Live Settings shows `Fast Groq passes. Latest schema probe: keys 1-2 and 4-6 restricted; keys 3 and 7 daily rate limited.` and `Last fallback. Latest schema probe HTTP 429 on keys 1-6; key 7 HTTP 200 without a validated schema.` NVIDIA NIM and Fish Audio stay checked, with Bedrock and Sonic disabled. Super VL was restored after the live check. A confirming NIM+Fish run stays blocked. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD 9eafab0 (2026-12-29)

**Decision.** After the Groq 20b and GLM note commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `9eafab0`. The working tree is clean.

**Verified:** Those docs still named `056b3b4` and still said docs and tests were dirty. Four baseline tests failed red because `056b3b4` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `9eafab0` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 168. Typecheck clean. Docs suite: 77 passed.

## Meetings list names a recorded Groq or OpenRouter family (2026-12-29)

**Decision.** The meetings list names NIM, Groq, and OpenRouter with the same badge helper as the meeting page. Bedrock and a missing provider stay unlabelled.

**Verified:** The meetings list still named only NIM. `a recorded free analysis family is named on the meetings list and the meeting page` failed red because `meetingProviderBadge("nim")` returned null. After the change, the helper names NIM, Groq, and OpenRouter, and the list and meeting page both use it. Live Kollab still has no recorded provider, so the list still shows no family badge. NVIDIA NIM and Fish Audio stay checked. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 169. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD b3f9d80 (2026-12-29)

**Decision.** After the meetings list provider badge commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `b3f9d80`. The working tree is clean.

**Verified:** Those docs still named `9eafab0` and still said docs and tests were dirty. Four baseline tests failed red because `9eafab0` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `b3f9d80` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 207. Jev: 30. Contracts: 11. Portal: 169. Typecheck clean. Docs suite: 77 passed.

## Meetings list and meeting page name a recorded Fish or ElevenLabs family (2026-12-29)

**Decision.** A stored recording projects its recorded speech family. The meetings list and the meeting page name Fish and ElevenLabs. Sonic, a missing family, and a transcript meeting stay unlabelled.

**Verified:** `get_meeting` omitted `speech_provider`. `test_a_recorded_speech_family_is_projected_and_a_missing_one_is_not_fish` failed red with `KeyError: 'speech_provider'`. After the change, a recorded ElevenLabs family is projected, and a missing family stays empty. Live Kollab still has no recorded speech family, so the list and meeting page still show no speech badge. NVIDIA NIM and Fish Audio stay checked. Two consecutive Super VL vision probes returned HTTP 503 on keys 1-7. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 208. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD 198e011 (2026-12-29)

**Decision.** After the speech family badge commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `198e011`. The working tree is clean.

**Verified:** Those docs still named `b3f9d80` and still said speech family badge, docs, and tests were dirty. Four baseline tests failed red because `b3f9d80` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `198e011` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 208. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 77 passed.

## Public job responses name a recorded analysis and speech family (2026-12-29)

**Decision.** A public job status, transcript, analysis, graph, and result event name the recorded analysis and speech families. A missing family stays empty. `POST /v1/jobs` still does not accept those fields.

**Verified:** Public job GET omitted `model_provider`. `test_a_public_job_names_a_recorded_family_and_leaves_a_missing_one_empty` failed red with `KeyError: 'model_provider'`. After the change, a recorded Groq and ElevenLabs family is named, and a missing family stays empty. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 209. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 77 passed.

## Architecture and next steps name HEAD ae0c5f7 (2026-12-29)

**Decision.** After the public job family commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `ae0c5f7`. The working tree is clean.

**Verified:** Those docs still named `198e011` and still said public job family projection, docs, and tests were dirty. Four baseline tests failed red because `198e011` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `ae0c5f7` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 209. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 77 passed.

## Fallback ledger stores a requested analysis and speech family (2026-12-29)

**Decision.** `MemoryPort.submit` stores a known requested analysis and speech family. A missing family stays empty. `get_meeting` can then name Groq and ElevenLabs after a fallback submit.

**Verified:** `MemoryPort.submit` accepted `model_provider` and `speech_provider` and stored neither. `test_submit_meeting_records_a_requested_family_and_leaves_a_missing_one_empty` failed red because `get_meeting` returned `model_provider` `None` instead of `groq`. After the change, a requested Groq and ElevenLabs family is named, and a missing family stays empty. NIM Super VL vision returned HTTP 503 on keys 1-7. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 211. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 78 passed.

## Architecture and next steps name HEAD 6ab63ef (2026-12-29)

**Decision.** After the fallback ledger family commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `6ab63ef`. The working tree is clean.

**Verified:** Those docs still named `abe92b3` and still said MemoryPort family store, docs, and tests were dirty. The dirty-row test failed red because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `6ab63ef` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 211. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 78 passed.

## Fallback ledger stores a requested purpose (2026-12-29)

**Decision.** `MemoryPort.submit` stores a stripped purpose of at most 2000 characters as context. A missing purpose stays empty. `get_meeting` can then name that purpose after a fallback submit.

**Verified:** `MemoryPort.submit` accepted `purpose` and stored none. `test_submit_meeting_records_a_requested_purpose_and_leaves_a_missing_one_empty` failed red with `KeyError: 'context'`. After the change, a requested purpose is named, and a missing purpose stays empty. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 213. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 79 passed.

## Architecture and next steps name HEAD 0529759 (2026-12-29)

**Decision.** After the fallback ledger purpose commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `0529759`. The working tree is clean.

**Verified:** Those docs still named `6ab63ef` and still said the fallback ledger purpose store, docs, and tests were dirty. Four baseline tests failed red because `6ab63ef` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `0529759` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 213. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 79 passed.

## Public job responses name a recorded purpose (2026-12-29)

**Decision.** A public job status, transcript, analysis, graph, and result event name the recorded purpose. A missing purpose stays empty.

**Verified:** Public job GET omitted `purpose`. `test_a_public_job_names_a_recorded_purpose_and_leaves_a_missing_one_empty` failed red with `KeyError: 'purpose'`. After the change, a requested purpose is named, and a missing purpose stays empty. NIM Super VL vision returned HTTP 503 on keys 1-7, then key 2 HTTP 429 and keys 1 and 3-7 HTTP 503. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 214. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 79 passed.

## Architecture and next steps name HEAD d5d3f13 (2026-12-29)

**Decision.** After the public job purpose commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `d5d3f13`. The working tree is clean.

**Verified:** Those docs still named `0529759` and still said the public job purpose projection, docs, and tests were dirty. Four baseline tests failed red because `0529759` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `d5d3f13` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 214. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 79 passed.

## get_meeting and a public job name recorded model overrides (2026-12-29)

**Decision.** `get_meeting` and a public job name recorded `slm` and `llm` model ids. The fallback ledger stores a requested override. A missing override stays empty.

**Verified:** `get_meeting` omitted `model_overrides`. `test_submit_meeting_records_requested_model_overrides_and_leaves_a_missing_one_empty` failed red with `KeyError: 'model_overrides'`. After the change, a requested override is named, and a missing override stays empty. Live Kollab `get_meeting` and a finished public job now include `model_overrides` and leave it empty when the meeting never stored one. NIM Super VL vision returned key 2 HTTP 429 and keys 1 and 3-7 HTTP 503. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 218. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 80 passed.

## Architecture and next steps name HEAD cff3ad4 (2026-12-29)

**Decision.** After the model override projection commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `cff3ad4`. The working tree is clean.

**Verified:** Those docs still named `d5d3f13` and still said the model override projection, docs, and tests were dirty. Four baseline tests failed red because `d5d3f13` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `cff3ad4` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 218. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 80 passed.

## get_meeting and a public job name recorded context names (2026-12-29)

**Decision.** `get_meeting` and a public job name recorded context names. A missing name list stays empty. Overview names those proper nouns.

**Verified:** `get_meeting` omitted context names. `test_submit_meeting_records_requested_context_names_and_leaves_a_missing_one_empty` failed red with `KeyError: 'context'`. After the change, requested names are named, and a missing name list stays empty. Live Kollab `get_meeting` leaves context empty when the meeting never stored names. A live public job named requested names, then cancelled. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 221. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 81 passed.

## Architecture and next steps name HEAD 5c64d72 (2026-12-29)

**Decision.** After the context names projection commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `5c64d72`. The working tree is clean.

**Verified:** Those docs still named `cff3ad4` and still said the context names projection, docs, and tests were dirty. Four baseline tests failed red because `cff3ad4` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `5c64d72` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 221. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 81 passed.

## A public job names recorded context file items (2026-12-29)

**Decision.** A public job status, transcript, analysis, graph, and result event name recorded context file items. A missing item list stays empty. Storage keys are never returned.

**Verified:** Public job GET omitted `items`. `test_a_public_job_names_recorded_context_items_and_leaves_a_missing_one_empty` failed red with `KeyError: 'items'`. After the change, a recorded item is named, and a missing item list stays empty. Live public job GET named `notes.md` after submit and did not return a storage key, then cancelled. NIM Super VL vision returned HTTP 503 on keys 1-7. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 222. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 81 passed.

## Architecture and next steps name HEAD ed5e11b (2026-12-29)

**Decision.** After the public job context items commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `ed5e11b`. The working tree is clean.

**Verified:** Those docs still named `5c64d72` and still said the public job context items projection, docs, and tests were dirty. Four baseline tests failed red because `5c64d72` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `ed5e11b` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 222. Jev: 30. Contracts: 11. Portal: 171. Typecheck clean. Docs suite: 81 passed.

## read_graph and the graph resource name recorded context (2026-12-29)

**Decision.** The first `read_graph` page and the graph resource name recorded purpose, names, and file items. A missing block stays empty. Storage keys are never returned.

**Verified:** `read_graph` omitted `context`. `test_read_graph_and_the_graph_resource_name_recorded_context_and_leave_a_missing_one_empty` failed red with `KeyError: 'context'`. After the change, a live MCP submit named purpose, names, and `notes.md` on `get_meeting`, `read_graph`, and the graph resource, then cancelled. Kollab `read_graph` left context empty, matching `get_meeting`. NIM Super VL vision returned HTTP 503 on keys 1-7. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 225. Jev: 30. Contracts: 11. Portal: 172. Typecheck clean. Docs suite: 82 passed.

## The meetings list looks up every row after a re-sort (2026-12-29)

**Decision.** The meetings list keeps looking up meeting ids that have not been asked yet. A row that moves after earlier lookups change their updated time still receives its status and title.

**Verified:** After a live cancelled meeting was listed, the row stayed `Untitled meeting` and `Cached` while `get_meeting` already reported `cancelled` and `graph items`. `a catalog lookup still reaches a row that moved after earlier rows change their updated time` failed red on a missing batch. After the change, that row named `graph items` and `Cancelled`. Portal suite: 172 passed. Typecheck clean.

## Architecture and next steps name HEAD cbec2b4 (2026-12-29)

**Decision.** After the graph context and catalog lookup commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `cbec2b4`. The working tree is clean.

**Verified:** Those docs still named `ed5e11b` and still said the graph context projection, the catalog lookup, docs, and tests were dirty. Four baseline tests failed red because `ed5e11b` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `cbec2b4` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 225. Jev: 30. Contracts: 11. Portal: 172. Typecheck clean. Docs suite: 82 passed.

## A public job names requested context files while waiting for the upload (2026-12-29)

**Decision.** A public job that asked for context files names those files as pending items while it is still waiting for the upload. A missing file list stays empty. Storage keys are never returned.

**Verified:** `POST /v1/jobs` with `notes.md` returned `awaiting_upload` and `items` `[]`. `test_a_public_job_names_requested_context_files_while_waiting_for_the_upload` failed red with `[] != [{'name': 'notes.md', ...}]`. After the change, a live create and GET named `notes.md` as pending and did not return a storage key, then cancelled. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 226. Jev: 30. Contracts: 11. Portal: 172. Typecheck clean. Docs suite: 82 passed.

## Architecture and next steps name HEAD 9ddf4f4 (2026-12-29)

**Decision.** After the awaiting-upload context items commit, the preservation ledger, architecture intro, gaps git row, and next-steps state name HEAD `9ddf4f4`. The working tree is clean.

**Verified:** Those docs still named `cbec2b4` and still said the awaiting-upload context items, docs, and tests were dirty. Four baseline tests failed red because `cbec2b4` is neither HEAD nor parent, and because porcelain was empty while those docs still said docs and tests were dirty. After the change, those docs name `9ddf4f4` and say the working tree is clean. A confirming NIM+Fish run stays blocked until NIM-path vision schema reads stay up. Worker suite: 597 passed, 1 skipped. API: 226. Jev: 30. Contracts: 11. Portal: 172. Typecheck clean. Docs suite: 82 passed.

## A downloaded brief names the recorded context (2026-12-29)

**Decision.** `brief.html` and `brief.pdf`, with or without a digest, name the purpose, the given names, and each reference file with its state and the reason it was not used. A meeting without context adds nothing, and a withheld brief stays unchanged.

**Verified:** `export/project.py` never read `graph.context`, while the Overview shows it under "Context used". `test_a_downloaded_brief_names_the_recorded_context_the_analysis_was_given` failed red on the missing heading and passes after the change. API suite: 227 passed.

## A stopped meeting does not say it is still reading a context file (2026-12-29)

**Decision.** For a cancelled or failed meeting or public job, a context item that was never read is projected as skipped with the reason "Not read: the meeting stopped first." Stored rows are not rewritten, so a reindex still reads the files.

**Verified:** Three of four stored local meetings that recorded context are cancelled and still hold `pending` items, which `get_meeting`, `read_graph`, and the public job named as `pending`. The portal does not show the context list on a stopped meeting. `test_a_stopped_meeting_or_job_does_not_name_an_unread_context_file_as_pending` failed red with `pending` and passes after the change. After restart, MCP `get_meeting` on a cancelled local meeting returned the item as `skipped` with that reason. API suite: 228 passed. Contracts: 11.

## A local NIM run reads frames through FreeRouter when NIM cannot (2026-12-29)

**Decision.** The owner allowed the local FreeRouter gateway as the last frame reader, and decided the open owner items: keep `[likely]` labels, no upload quota for now, and deploy staging without a sign-in in front of the portal. On a local NIM run with a gateway key, a frame NIM cannot read goes to `fr-vision`; the meeting names how many frames the gateway read, on a cached replay too. Staging never uses the gateway.

**Verified:** NIM had no working picture model: Super VL HTTP 503, Nano Omni and Kimi timed out, Gemma 404, GLM 429. `tests/worker/test_gateway.py` and the new ingest test failed red before `bedrock/gateway.py` existed. The real `frame` prompt and schema then validated three times in a row on a Kollab frame through the fallback (11.6, 7.2 and 7.2 s). Worker suite: 602 passed, 1 skipped. API: 228.

## Staging can build and read its keys, and cannot call Bedrock (2026-12-29)

**Decision.** The API and worker images no longer copy a `cache/` folder that does not exist (which also kept local meeting data out of images). Fish keys come from a secret `axion-meeting-staging/fish`, read like the NIM one. No staging role can invoke a Bedrock model: the grants are gone and every role denies `bedrock:*`.

**Verified:** `tests/worker/test_fish_keys.py` failed red (3 of 4) before the loader changed. `cdk synth` succeeds; the only Bedrock statements in the template are three Denies. Worker suite: 606 passed, 1 skipped. API: 228. Not deployed yet.

## A busy gateway no longer fails the meeting (2026-12-29)

**Decision.** The gateway reads at most two frames at once and is asked again after 15, 30 and 60 s. Once it has read a frame, a later frame it cannot read is skipped and counted instead of failing the meeting; after three in a row it is not asked again. A gateway that never answers still fails the meeting.

**Verified:** The first SBC confirming run showed `fr-vision` HTTP 502/503 under the frame reader's parallel load ("No eligible upstream model is currently available"), which would have failed the meeting; the run was cancelled. The two new tests failed red before the change. Worker suite: 607 passed, 1 skipped.

## Notes about unread or rerouted frames reach every reader (2026-12-29)

**Decision.** "N video frames could not be read" and "N video frames were read by the local FreeRouter gateway" are named on the Overview, `get_meeting`, the first `read_graph` page, the partner graph and the downloaded brief. They are no longer joined into the video transcript when a meeting has no screens.

**Verified:** The worker stored those notes as observations and no surface read them, so the earlier entry's "the meeting says so" was not yet true for a reader. `test_notes_about_unread_or_rerouted_video_frames_reach_every_reader` failed red before the change. API suite: 229 passed. Portal: 173. Typecheck clean.

## Analysis waits out a busy model host (2026-12-30)

**Decision.** When every model and key fails for a passing reason (429, 5xx, a timeout or a dropped connection), an analysis call waits 60, 180, 300 and 600 s and asks again, honouring cancel.

**Verified:** The first SBC rerun failed at the walkaway after 3.9 hours, with 750 HTTP 429s against 249 answers from Super VL. The second run used the waits four times and finished. Worker suite: 616 passed, 1 skipped.

## SBC confirming run (2026-12-30)

Meeting `3SkgJMPBM4zoO_n0`, NIM text and Fish speech; 160 video frames read through the local FreeRouter gateway. Finished as `needs_review` after 6.7 hours.

| Run | Faithfulness | Completeness | Usefulness | Actions | Attribution | Noise | Actions listed / valid |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Round 13 | 4 | 3 | 3 | 3 | 3 | 3 | 14 / 11 |
| Confirming run | 3 | 4 | 3 | 5 | 3 | 3 | 13 / 13 |

**Decision.** The claim-check paragraph stays: neither revert condition is met (completeness rose, valid actions rose from 11 to 13).

**Limits.** Round 13 used Haiku evaluators and this run used Nemotron 3 Ultra (`scripts/score_walkaway.py`), so the two rows are not a like-for-like comparison. It is one recording with one evaluator. The sales-call recording is not on this machine, so it was not rerun. Three of the five faults are the writer's: an example figure ("about 100") stated as a count, and two decisions with no decider although the transcript names them.

## The walkaway's figure sentence reads as a sentence (2026-12-30)

**Decision.** The sentence code adds for omitted figures names each value with its label, takes only figures on a line with a confirmed figure claim, and starts "Figures mentioned:". A figure may not repeat a number more often than its line does.

**Verified:** The confirming run's summary ended in eight labels run together with no values, and listed "14 of 14" from a line that only said "12 of 14"; both were two of its five faults. The stored walkaway keeps them; new analyses do not.

## Staging reads frames with Haiku when NIM cannot (2026-12-30)

**Decision.** The owner allowed it. The worker role may invoke Claude Haiku only; the API and sandbox roles still deny Bedrock. Local runs never use it.

**Verified:** The Converse request builder dropped image parts, so a Bedrock frame read had no picture; a Lambda worker could not resolve its role's credentials. Both are fixed. Tests and `cdk synth` pass. No Bedrock call has been made.


**Live check (2026-12-30):** on meeting `3SkgJMPBM4zoO_n0` the gateway note shows on the portal Overview, in `get_meeting`, on the first `read_graph` page and in `brief.html`.

## Staging runs the current release (2026-12-30)

**Decision.** Deployed `a44165a` to `axion-meeting-staging`, then the web image again with the MCP guide moved to `/mcp-guide`. Staging keeps no sign-in in front of the portal and reads frames with Haiku when NIM cannot, both as the owner chose.

**Verified:** `/health` and `/` answered 200 from cold in about 6 s; `/mcp` without a key answered 401; the portal listed the stored meetings; `/mcp` had returned 401 to the browser, and `/mcp-guide` answers 200. No provisioned concurrency, ECS service, running task, NAT gateway, load balancer or schedule, and the work queue was empty. The previous image digests are in `.local/run/staging-rollback-2026-12-30.txt`.

**Not verified:** no analysis has been run on staging since this deploy, and no Bedrock call has been made. `BedrockBudgetHardCapDeny` attaches to an IAM group, so it does not stop the worker role; the two staging cost budgets only notify.

## The first analysis on staging found three faults (2026-12-30)

A 51-second synthetic video meeting, run on staging with the owner's agreement.

**What worked.** Upload, the Fargate task (4 minutes, exit 0), Fish transcription, NIM analysis and playback. The meeting held the one decision, both actions with their due dates and both figures.

**What failed, and the fix.**

- A meeting page could fail to open with `Server session is not initialized`: the `initialized` notification reached a different Lambda instance from the session. A Lambda instance no longer waits for it.
- Haiku answered all seven frames and every answer was rejected. The Converse schema conversion removed the frame's `title` field along with the `title` keyword. Field names are now kept.
- The meeting said both "7 frames could not be read" and "7 frames were read by AWS Bedrock". Rejected answers are no longer counted as readings.

The player also kept saying "Loading" when fetching the playback link had failed, which is what happens while a meeting is still being analysed. It now says the recording plays once the analysis has finished, fetches the link again when the status changes, and reports any other failed fetch.

**Verified:** each fault has a test that failed or could not exist before the fix. Worker suite 624 passed and 1 skipped before the note-count change, with the related files (63) passing after it. API 231, portal 175, typecheck clean.

**Rerun after the fixes (same day, `26f8584` web, `fa43d12` API and worker).** The same video read its slide: the brief lists the screen "Pilot launch plan (test slide)" with its text, says 7 frames were read by AWS Bedrock and reports none unread. The meeting page opened and the video played. 14 Haiku calls were made across the two runs. The NIM text steps met rate limits, and the second run took over ten minutes against four for the first.

Afterwards both test meetings were removed from the list (the portal's delete keeps the recording and analysis). Staging had no running task, ECS service, provisioned concurrency or queued message.

## Who decided, and figures that were only examples (2026-12-30)

**Decision.** When several voices are on a decision's lines, the one voice that says "we decided" or "we agreed" is named as the decider; a question, condition, denial or report does not count. A figure spoken after "I would say", "let's say", "for example" and the like is kept and labelled "(spoken as a guess or example)".

**Verified:** Three tests, two failing before the change. On the SBC transcript the decider rule matches one line (the CRM decision at 31:24) and the figure rule marks only "about 100" of the ten listed figures.

**Limits.** The other decision without a decider (the two demo day landing pages) stays unnamed: one person proposed it and another accepted it tentatively. The stored SBC walkaway is unchanged and has not been rescored.


## Frame reads where the screen changes (2026-12-30)

**Decision.** The owner raised the frame cap to about 300 and asked for reads to be spent wisely. A recording gets the same evenly spaced 160 reads as before. Reads past that, up to 300 in all, go only midway between two frames that show different screens, until the change is pinned to within eight seconds. A frame that repeats the last picture read (at most 0.05% of pixels changed) is not read again.

**Measured, no model calls.** With 300 samples of the 81-minute Kollab recording and the 55-minute SBC recording, the repeat check skips none at that threshold: the webcam tiles move in every sample. A looser threshold (0.5%) would skip 8 to 22% but could miss a speaking mark moving between name tiles, so it was not used. The repeat check saves reads only on still recordings, such as slides with no camera.

**Not verified.** The extra reads have unit tests only; no long recording has been read with a vision model since the change.

## Offers are actions, labelled "Offered" (2026-12-30)

**Decision.** In a sales or customer call, the writer now lists a step the vendor offers and the customer has not taken up as an action. Code labels an action "Offered" (portal, downloads, API field `offer`) from its quoted words when nobody agreed; the label applies in any meeting.

**Measured on NVIDIA NIM.** An invented 18-line sales call, two runs: the three untaken offers were listed and labelled, the accepted offer and the firm promise came out agreed, and neither product capability remark was listed. The real sales call recording is not on this machine.

## A second pass over the stretches nothing cites (2026-12-30)

**Decision.** When long stretches of the transcript (120 words or more each, 600 in all) are cited by no item, those lines are written up once more and new actions, disagreements, positions, risks and concepts are added. Decisions, figures and questions are not taken, and an item that repeats any section is dropped. It costs one more model call on long recordings.

**Measured on the stored 55-minute SBC meeting.** The first summary left 4,225 of 7,812 words in uncited stretches. Untrimmed, the second pass added 35 items; an independent Haiku check judged 16 good, 11 repeats, 7 weak and 1 wrong, and the blind NIM scorer's faults rose from 2 to 5. That led to the trims above.

**After the trims.** 15 items were added, 12 of them judged new and useful against the same audit. Over three scorer runs each, without and with them: faithfulness 4.0 and 3.7, completeness 4.3 and 4.0, usefulness 4.0 and 4.3, actions 4.3 and 3.7, noise 3.3 and 3.7. Run-to-run spread on the unchanged summary was as large as the differences, and only one fault in the three runs came from an added item. **The scorer shows no completeness gain**: it checks eight key points, which the first summary already carried. The owner chose to ship it on 2026-12-30.

**Also fixed.** The read path appended figure labels to the summary with no values, which read as nonsense. It now writes "Figures mentioned: ..." with at most three, and no figure spoken as a guess.

## A misheard name is not a second person (2026-12-30)

**Cause.** The SBC summary showed both "Maddy" and "Marty", though only Maddy was there. Speech-to-text wrote "Marty" twice when Maddy was addressed, a small leftover voice (36 short lines) was named from it, and the writer copied the name into the summary and two actions. Every name tile said "Maddy".

**Decision.** A heard first name that is on no tile and sounds like exactly one name that is (no silent "r", "t" as "d") is written as the tile spells it, in the walkaway and in identity fusion, and does not name a second voice. The transcript keeps what was heard. Meetings already analysed keep the old name until they are analysed again.

## A sliver of audio no longer fails a whole meeting (2026-12-30)

**Cause.** A 25-minute test recording ran 0.3 seconds past a five-minute boundary. Audio is sent in five-minute pieces, so the last piece was 342 bytes; Fish rejected it (HTTP 400, `audio_too_short`) and the meeting failed, after the other five pieces had been transcribed. The failure was reported two hours later, when the frame reader finished.

**Decision.** A last piece shorter than a second goes with the piece before it. A failed transcription now stops the frame reader, so the error is reported at once and no further picture reads are spent.

## A busy host no longer throws away a finished summary (2026-12-30)

**Cause.** A 25-minute test analysed for 5.6 hours and then failed. The summary had been written; its second check timed out on NVIDIA's free hosts, was retried through every wait for about four hours, and that failure failed the meeting.

**Decision.** Passes that only check or improve a finished result (summary review, second pass over uncited lines, question check, screen readings, chart) are now dropped when the host is busy, and the meeting publishes with what it has. A refused key or model still fails the meeting. The review, question check, screen and chart calls wait once, not four times. A summary published this way has not had its second check, and only the worker log says so. Unit tested; not yet seen live.

## The 25-minute check, and one person named twice (2026-12-31)

**Run.** 25 minutes of the SBC recording (minute 14 to 39) on free NIM, Fish and FreeRouter frames, with no Bedrock. A first try hit the sliver fault above and a second the busy-host fault above. The third was interrupted by the local app stopping (cause unknown), resumed on restart and finished at `needs_review`. The summary review was skipped as models were busy, and the meeting still published, which is the earlier fix working on a real run. The second pass ran, no frames were reported unread (read before the interruption and cached), the brief used "Maddy" and never "Marty", and one action is labelled as an offer. This run was not scored.

**Found.** The summary said "to Maddy and Maddy": the diarizer split one person into four voices, too much talk-over to merge them safely. A name repeated in a list is now written once in new analyses, downloads and the portal. Voices are not merged, so the transcript and people list still show each voice. Two different people with the same first name would also read once in such a list.

**Still open from this result.** Some actions are too vague to use ("will probably do that soon", "send something over").

## Actions that name nothing to do (2026-12-31)

**Cause.** The claim stage records a reply such as "Yeah I'll probably do that um soon" as a commitment, and both the action list and the summary writer repeated it as "will probably do that soon".

**Decision.** The writer and its review are told to say what "that" or "it" stands for, and to leave the action out when no line says and there is no recipient or time. In code, a task that is only a doing word, a pronoun and filler, with no due date, is not listed. It stays as a claim.

**Measured** on the stored 25-minute transcript, free NIM (nemotron-3.5-super), two runs each. Old wording: 11 and 11 actions, "probably do that soon" in one run. New wording: 10 and 11 actions, in neither, and no other action lost. "Send something over today" stayed in all four runs, on purpose: it has a recipient and a time, and no line says what. On the three stored meetings the code rule removes three rows and nothing else.

**Limits.** Two runs a side is a small sample. The code rule misses a longer form such as "will probably do that soon, showing something"; only the wording covers it. Meetings already analysed keep their actions. Not yet on staging.

## An action nobody took on (2026-12-31)

**Seen.** A summary listed "Jason will do a task in Airtable" where the line said "I cannot do that in Airtable".

**Cause.** A listed action needed no check of its meaning. It was accepted when a few words the writer quoted appeared in a cited line, or when the writer cited any confirmed claim, including one that says "cannot". The line itself held two people's words under one voice.

**Decision.** Every listed action is checked against its cited lines and the lines beside them (`meeting.action_check.v1`). A yes must quote words from those lines and keeps it. Removing one takes two checks that agree. If no check can run, only a claim-backed action stays.

**Measured** on free NIM. The claim entailment prompt was tried first and was not enough: it passed the false action once in three and rejected real ones. The new check, run through the worker code three times: 33 of 34 actions from three stored meetings kept every time, the false one removed every time, and 45 of 45 verdicts right on 15 made-up cases (refusals, past events, general practice, unaccepted asks against real promises and offers).

**Costs and limits.** About one call per action, two for a rejected one; on NIM this added a few minutes a meeting. The cases are few, and wrong voice attribution inside one line is not fixed by this.
