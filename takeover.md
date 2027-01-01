# Takeover: Quotient next coding session

_Written: 2026-12-29. Start from `handoff.md`, then do the steps below in order._

**Now true:** `main` is at `8f05527`, parent `9ddf4f4`, pushed to `origin/main`. Local API and portal health were 200. The quality goal is still active.

## 0. Boot checks
1. `cd /Users/liamle/Downloads/Axion/quotient`
2. Run `graphify query "remaining honesty gaps public jobs MemoryPort vision confirming run"` before Read, Grep, Glob, or Bash exploration.
3. `git status --short --branch` and `git log -3 --oneline`. Expect `main...origin/main`. If `handoff.md` and `takeover.md` are untracked, that is this handover, not a product regression.
4. Restore `graphify-out/cache/last_query_stamp` after graphify queries.
5. Confirm health: `curl` `http://127.0.0.1:8080/health` and `http://127.0.0.1:3000/`. If either is down: `./scripts/stop-local.sh && ./scripts/start-local.sh`. The start script stays running; health 200 is success.
6. Do not print `.env` values, tokens, signed URLs, or session ids.

## 1. Keep these constraints
- Free providers only: NIM default, Fish default. No Bedrock, Sonic, Pegasus, or other AWS-billed model calls.
- Do not start the confirming run while NIM-path vision is 429, 503, or timeout.
- Two consecutive matching probes before changing Settings or docs catalogue wording.
- Suites separately:
  - `.venv/bin/python -m pytest tests/worker -q --tb=line`
  - `.venv/bin/python -m pytest tests/api -q --tb=line`
  - `.venv/bin/python -m pytest tests/jev -q --tb=line`
  - `.venv/bin/python -m pytest tests/contracts -q --tb=line`
  - `.venv/bin/python -m pytest tests/api/docs.py -q --tb=line`
  - from `apps/web`: `node --import ./tests/register.mjs --test "tests/*.test.ts"` and `./node_modules/.bin/tsc --noEmit`
- After a product commit, docs still name the previous product hash until a HEAD-naming commit. Tests accept HEAD or parent.
- Commit with `commit-tree` as `Lelekhoa1812 <binkhoa1812@gmail.com>`. No `Co-authored-by`. Push `origin/main` only for authorized product work.
- Do not mark the goal complete.

## 2. Recheck free vision
1. Last recorded: NIM Super VL vision HTTP 503 on keys 1-7; Super VL text 200; Nano Omni schema validated twice; Nano Omni vision timed out; OpenRouter Super VL vision 503; Particle Kollab frame schema validated twice. See `docs/next-steps.md:19-26`.
2. Last recheck 2026-12-29 about 21:41: still 503 on keys 1-7. Re-run `/tmp/quotient-super-vl-vision-recheck.py` or the current Super VL vision probe before any confirming run. Do not change catalogue wording unless two consecutive probes match.
3. If two consecutive NIM-path vision schema reads validate on a real Kollab frame, then and only then start the confirming run in `docs/next-steps.md:21-26`. Use NIM+Fish. Do not reindex Kollab on Bedrock, Sonic, or Pegasus.
4. After a failed confirming run, keep original Kollab `vMXMY-fqe2sxPGzO`.

## 3. Next measurable product hunt
Work one gap at a time. Reproduce, write a failing test, fix the shared cause, run the affected suite, live-check, ledger, commit, push, then name HEAD.

Current candidates, in order:
1. Closed as not a defect (checked 2026-12-29): MemoryPort returns `None` for context. MCP (`apps/api/quotient/mcp/tools.py`, `_prepare_context`) and public jobs (`apps/api/quotient/public/jobs.py:71-73`) then refuse with a plain "object storage is not configured" message, and `tests/api/tools.py:235` covers the MCP case. A local start fails loudly instead of using this fallback (`apps/api/quotient/worker/port.py:176-179`). No change needed.
2. Completeness stays 3. That needs the confirming run, not another digest prompt experiment. Rejected experiments are listed in `docs/next-steps.md` Do not do.
3. Owner-blocked, do not silently implement: claim-gated walkaway, staging Cognito/portal auth, per-user upload quota, CSP. See `docs/next-steps.md:61-66`.

Already closed, do not redo unless a test fails:
- `read_graph` and the graph resource name recorded context (`cbec2b4`).
- Meetings list catalog lookup after re-sort (`cbec2b4`).
- Waiting public job names requested context files (`9ddf4f4`, `apps/api/quotient/public/jobs.py:92-95`, `tests/api/public.py:782`).

## 4. Live checks that already passed this close
- Waiting public job create and GET named `notes.md` as pending, no storage key, then cancelled.
- Kollab graph context was empty on `get_meeting`, `read_graph`, and the graph resource, matching each other, in the previous continuation. Unverified this close: repeat that MCP read if you change projection again.
- Public-job meetings are not readable as local MCP `local-dev`. Probe MCP submits on the local subject.

## 5. After each product fix
1. Update `docs/quality-ledger.md`, `docs/next-steps.md`, and architecture docs.
2. `graphify update .`, remove `graphify-out/2026-12-29/` if recreated, restore the query stamp.
3. Commit product files, push, then name HEAD in the preservation ledger, architecture intro, gaps git row, and next-steps state. Commit and push that naming change.
4. Leave `handoff.md` and `takeover.md` uncommitted unless the user asks to commit them. If they stay untracked, docs tests need the Dirty files row to say dirty.

## 6. Definition of done for this takeover
- You have rechecked vision or recorded that it is still down.
- You have either closed the next measurable gap with a red-then-green test and a live check, or recorded why it is blocked.
- Suites for the touched surface pass.
- Product commits are on `origin/main` with the required identity.
- The goal is still active unless 0 measurable gaps are actually gone.
