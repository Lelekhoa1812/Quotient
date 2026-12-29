# Architecture gaps and discrepancies

Items where documentation, infrastructure, or expectations diverge from **verified** application code. Uncertainty is stated explicitly; nothing below is marked implemented without evidence.

## G1 — Durable meeting state (staging / production)

| Source | Claim |
| --- | --- |
| `README.md` Known limitations | Locally, meetings are kept in `.local/run/meetings.json`. Outside local mode, with `ARTIFACTS_BUCKET` set, they are read from and written to `state/meetings.json`. DynamoDB tables from the stack are not used for meetings. |
| `apps/worker/quotient/port.py` | Local mode persists to `.local/run/meetings.json` with file locking. Non-local mode with `ARTIFACTS_BUCKET` reads and writes `state/meetings.json` |
| `apps/api/quotient/seed.py` | Conditional S3 puts use If-Match / If-None-Match |
| `apps/api/quotient/worker/memory.py` | Non-local fallback can degrade to in-memory `MemoryPort` if worker load fails |

**Gap:** Meeting ledgers are stored as one S3 JSON object, not in the `axion-meeting-staging-*` DynamoDB tables.

**Impact:** A lost conditional put is retried after re-merge. DynamoDB remains unused for live meeting rows.

---

## G2 — Step Functions `MeetingMachine` vs worker `Port`

| Source | Claim |
| --- | --- |
| `infra/cdk/workflow/machine.py` | SQS token stages: media → sonic∥pegasus → ten council stages → exports |
| `infra/cdk/quotient/stack.py` | `STATE_MACHINE_ARN` on the API Lambda, worker Lambda, and worker task |
| `apps/**` grep `STATE_MACHINE` | **No references** |
| `infra/cdk/compute/cluster.py` | SQS invokes `lambda_runner.handler` |

**Gap:** CDK defines a distributed workflow. Local analysis is `Port._analyze` → `loop/quality.run` in the API process. Staging SQS invokes `lambda_runner.handler`, which starts a one-off Fargate task or runs `port._analyze` in the worker Lambda.

**Status:** SFN is **CDK-only** relative to `apps/`. Application source starts analysis from the queue through `lambda_runner.handler`. It does not start the state machine.

---

## G3 — Staging Lambda worker vs in-process worker

| Source | Claim |
| --- | --- |
| `scripts/start-local.sh` comment | Worker in-process via `load_worker_port` |
| `infra/cdk/compute/cluster.py` | Lambda worker fed by the SQS work queue; one-off Fargate when the long-job task is configured |

**Gap:** Local analysis stays in-process. Staging SQS invokes `lambda_runner.handler`, which waits for the stored meeting row. It starts a one-off Fargate task running `apps/worker/task_runner.py` when the long-job task is configured. Otherwise it runs `port._analyze` in the worker Lambda.

**Action for operators:** Confirm the worker image still starts `lambda_runner.handler`, that the Fargate override still runs `task_runner.py`, and that a missing long-job task still runs analysis in the worker Lambda.

---

## G4 — `docs/staging.md` vs CDK template

| Topic | Current staging doc | Template evidence (`infra/cdk/`) |
| --- | --- | --- |
| Compute | Lambda behind CloudFront | Lambda api, web, and worker; no API autoscaling max |
| DynamoDB table count | Four tables including `keys` | Four tables including `keys` |
| ECR repos | api, web, worker | api, web, worker |
| Log groups | api, web, worker, sandbox, states | Five log groups including web |

**Status:** `docs/staging.md` matches the CDK table, repository, and log-group counts. Prefer CDK source and [diagrams/10-infra-staging.mmd](./diagrams/10-infra-staging.mmd) if the human doc drifts again. Remaining staging auth drift is G7.

---

## G5 — Integration DynamoDB / S3 jobs vs MCP tasks

| Component | Scope |
| --- | --- |
| `mcp/tasks.py` `TaskBoard` | In-memory per API process |
| `public/jobs.py` `JobBoard` | File or Dynamo + S3 when env tables set |

**Gap:** Two job systems. A running MCP task is kept past its TTL; a finished task is dropped once that TTL has passed.

---

## G6 — Checkpoint store vs CDK `checkpoints` table

| Source | Behavior |
| --- | --- |
| `apps/worker/loop/store.py` | `MemoryStore` — process memory only |
| `infra/cdk/storage/tables.py` | `checkpoints` DynamoDB table provisioned |

**Gap:** Table exists in IaC; worker quality checkpointing does not use it in traced code.

---

## G7 — OAuth / TLS staging

| Source | Behavior |
| --- | --- |
| `infra/cdk/auth/pool.py` | Callbacks `http://localhost:3000` |
| `infra/cdk/compute/cluster.py` | CloudFront HTTPS in front of Lambda Function URLs |
| `MCP.md` / README | Production auth expectations |

**Gap:** Staging TLS is CloudFront HTTPS. Cognito callbacks stay localhost-oriented; not production-hardened as-is.

---

## G8 — Planned / partial features (README-aligned)

| Feature | Evidence |
| --- | --- |
| Long recording soak | README: 84-minute run never completed |
| Production licence / security policy | README ownership section |
| Durable exports after API restart | `port.py`: `burned.mp4` and in-memory `_exports` not in JSON file |
| Second-tier "likely" in brief | Implemented as confidence marker in portal; gate still treats non-supported as review |

---

## G9 — Graphify index staleness

| Item | Value |
| --- | --- |
| `graphify-out/GRAPH_REPORT.md` | Rebuilt 2026-12-29 |
| Git HEAD at doc time | `0529759` |

**Gap:** Graph-assisted discovery may miss later edits. Run `graphify update .` after substantive changes.

---

## G10 — Worker idle modules

| Path | Note |
| --- | --- |
| `apps/worker/idle.py` | Worker image default command in `apps/worker/Dockerfile`. It stays up and does not read SQS. |
| `apps/worker/media/idle.py` | Visual-idle span helpers. `tests/worker/test_media.py` imports `idle_spans`. No `apps/` production caller of `idle_spans` or `frame_metrics` was found. |

**Status:** These modules are unrelated. `idle.py` is the image keep-alive. `media/idle.py` is visual-idle detection, currently unused on the traced analysis path.

---

## Validation limitations

- No live staging Lambda or Bedrock calls were made during architecture documentation.
- Test suites (`tests/`) prove contracts offline with fake transports; they do not prove staging wiring.
- Mermaid diagrams validated syntactically via `@mermaid-js/mermaid-cli`; semantic accuracy depends on source citations in [COMPONENT_INVENTORY.md](./COMPONENT_INVENTORY.md).
