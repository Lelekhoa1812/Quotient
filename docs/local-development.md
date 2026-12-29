# Local development

Run `scripts/start-local.sh` for the portal and MCP server. When MinIO is
available in the Docker container `engine-minio-1`, use
`scripts/start-local-minio.sh` to start the same app with bucket
`axion-meeting-local` at `http://127.0.0.1:9000`. It creates the bucket when
it does not exist.

The MinIO launcher reads its credentials from the container and passes them to
the media upload subprocess only. Keep `QUOTIENT_S3_ACCESS_KEY_ID` and
`QUOTIENT_S3_SECRET_ACCESS_KEY` separate from the normal `AWS_*` credential
chain. The endpoint, bucket, and credential variable names can be overridden
through the corresponding `QUOTIENT_*` environment variables.

With no S3 endpoint, the portal PUTs the recording and any reference files to
this computer and the worker reads those files. MCP names those targets as
upload targets; the PUT writes the file to disk. With `QUOTIENT_S3_ENDPOINT_URL`
set, the worker uploads the media to that local endpoint. Audio transcription
uses Fish Audio or ElevenLabs. Frame reading uses sampled frames. A live
Pegasus scan is not started.

In local mode, meeting projections are saved atomically in
`.local/run/meetings.json` so they survive an app restart. An analysis interrupted
by a restart is automatically queued again from its source media; binary export
bytes are not stored in this JSON file. With no local S3 endpoint, playback
streams the recording from disk. With MinIO, playback uses a one-hour presigned
URL. Both support browser byte-range requests for seeking.

During analysis, task progress messages report the active pipeline phase. The
progress bar stays indeterminate while model work is in progress because the
number of model calls depends on transcript length and evidence.

## Behaviour to know about

**Auth bypass.** `QUOTIENT_AUTH_BYPASS=1` is honoured only when `QUOTIENT_ENVIRONMENT=local`
(`scripts/start-local.sh` sets both). With the environment unset or anything else, it is ignored
and requests need a real token. Staging and production always ignore it.

**Playback.** With no local S3 endpoint, the player streams the recording from disk.
In local MinIO mode the worker uploads a playback copy to
`derivatives/<meeting_id>-0.mp4` and the player signs that key; the submitted `object_key` is only
a fallback. A recording with no picture plays in an audio control. A meeting that never ingested
anything gets no playback URL.

**Failures.** `failure_message` is a plain sentence ("This file is not a readable audio or video
recording."), never a path or command. The full exception is written to the API log
(`.local/run/api.log`, line starting `analysis failed:`).

**Cancel and restart.** Cancelling stops the audio stream and every later model call. After an API
restart, unfinished meetings resume from their source, at most twice (`MAX_RESUMES`); a third
interruption fails the meeting.

**Transcription recovery.** A transcription segment the provider rejects is retried once, then
re-run in 90-second windows; only windows that still fail are marked "Not transcribed" and listed
as coverage gaps. Configuration failures (no model access, HTTP 401/403) fail the meeting instead.
If nothing at all could be transcribed the meeting fails.

**Timeouts.** ffmpeg and ffprobe calls time out after `QUOTIENT_MEDIA_TIMEOUT_SECONDS` (default
3600; ffprobe 120) and uploads after `QUOTIENT_UPLOAD_TIMEOUT_SECONDS` (default 1800).

**Settings page.** Choose the text analysis family, the transcription service, and the fast and
long-reasoning models. API keys for this computer are writable; a blank service key keeps the one
already saved. The models in use are shown for reference. Changing settings requires a same-origin
JSON request.

**Downloads.** `brief.pdf` and `brief.html` of a meeting that needs review carry a "Partial brief"
notice. A digest brief that includes likely items says so; a brief with no digest carries the
confirmed sentences. The Downloads page names unevaluated visual lenses as not analysed. The
Transcript lists stored screens when observation notes are missing, and names
those same unevaluated visual lenses. The
`quotient://meetings/{id}/brief` resource still reports `withheld: true`; that MCP contract is
unchanged.

**Benchmark harness.** `.venv/bin/python scripts/bench_meeting.py <object_key> <label>` submits a file under
`derivatives/` and writes `submitted/result/summary/graph` JSON to `.local/run/bench/`. See
`docs/quality-ledger.md` for results.

**Long recordings and keys.** Transcription streams in real time (about 6 minutes per segment,
so an 84-minute recording takes 84+ minutes) and needs a valid Fish Audio or ElevenLabs key the
whole time. An HTTP 401/403 re-reads the credentials once; if the key is refused the meeting
fails with "Check the key in Settings, then start the analysis again." Finished segments are saved to
`.local/run/transcripts/` (private, keyed by owner, exact audio, model, prompt version and context
names; pruned after 7 days or past 25 files), so starting the analysis again streams only the
missing segments. Set `QUOTIENT_TRANSCRIPT_CACHE_DIR=off` to disable it or to a directory to enable
it outside local mode. Segments that lost a window to the provider are not saved.
