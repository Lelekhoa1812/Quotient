# Quotient staging

Sydney stack for account `255834078973`, region `ap-southeast-2`, prefix `axion-meeting-staging`. The template is synthesized from `infra/cdk`.

The stack creates a new VPC `10.50.0.0/16`. `10.40.0.0/16` is already `kollab-staging-vpc` in this account. The stack does not reference, peer with, or modify `10.30.0.0/16` or `10.20.0.0/16`.

## Deploy

From `infra/cdk`, with Python 3.12:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
npx --yes aws-cdk@2.1144.0 bootstrap aws://255834078973/ap-southeast-2
npx --yes aws-cdk@2.1144.0 deploy axion-meeting-staging --parameters AlarmEmail=operator@example.com
```

Replace `operator@example.com` with the inbox that should receive billing mail. `cdk synth` does not need the parameter. `cdk deploy` does. Confirm the SNS subscription email after deploy, or the alarms stay silent.

Library pin: `aws-cdk-lib==2.272.0` in `requirements.txt`. CLI pin: `aws-cdk@2.1144.0` (the CLI package is not published as `2.272.0`). Bootstrap once per account and region. The default security group restriction is a custom resource and uses the bootstrap bucket.

`cdk.context.json` caches the two availability zones chosen for this account. Keep that file so a later synth does not look up zones again.

A full 84-minute meeting uses the configured Fargate handoff, or the worker Lambda if that task cannot start. It is not part of deploy or CI. The budgeted live test is the 5-minute slice.

## Current deployment: Lambda, nothing always on

The stack now runs on **Lambda behind CloudFront** and sleeps at zero when idle. There is no ECS service, ALB or NAT gateway in use.

| Piece | What runs it |
| --- | --- |
| Portal | Lambda `axion-meeting-staging-web` (arm64 image, 1 GB) |
| MCP API | Lambda `axion-meeting-staging-api` (arm64 image, 2 GB, Lambda Web Adapter) |
| Analysis | Lambda `axion-meeting-staging-worker` (arm64 image, 2 GB, 900 s), fed by the SQS work queue |
| Routing | CloudFront: `/mcp`, `/v1`, `/health`, `/warmup`, `/.well-known` go to the API, everything else to the portal. The portal's MCP guide is at `/mcp-guide`, because `/mcp` is the endpoint |

Ship a change:

```bash
R=255834078973.dkr.ecr.ap-southeast-2.amazonaws.com
aws ecr get-login-password --region ap-southeast-2 | docker login --username AWS --password-stdin $R
for s in api worker web; do
  docker buildx build --platform linux/arm64 --provenance=false --sbom=false -f apps/$s/Dockerfile \
    --output type=image,name=$R/axion-meeting-staging-$s:staging,push=true,oci-mediatypes=false .
done
(cd infra/cdk && npx --yes aws-cdk@2.1144.0 deploy axion-meeting-staging --parameters AlarmEmail=<inbox>)
for f in api worker web; do aws lambda update-function-code --function-name axion-meeting-staging-$f --image-uri $R/axion-meeting-staging-$f:staging; done
```

Lambda cannot read the attestation manifest `buildx` adds by default, so `--provenance=false --sbom=false` and Docker media types are required. A new image only runs once `update-function-code` points the function at it.

**NVIDIA NIM keys** live in Secrets Manager secret `axion-meeting-staging/nim` as `{"keys": ["nvapi-...", ...]}`. The stack grants read to the API and worker roles and passes the name as `NIM_SECRET_ARN`. Create or rotate it with `aws secretsmanager put-secret-value`; never put the keys in an environment variable.

**Fish Audio keys** live in Secrets Manager secret `axion-meeting-staging/fish` as `{"keys": ["...", ...]}`. The stack grants read to the API and worker roles and passes the name as `FISH_SECRET_ARN`. Create or rotate it with `aws secretsmanager put-secret-value`; never put the keys in an environment variable.

**Uploads and Lambda instances.** A task lives in the memory of one Lambda instance, so the portal does not wait for an upload inside a task. It asks `submit_meeting` for a signed target (no task), uploads the file straight to S3, then calls `submit_meeting` with the stored key and follows the meeting by id. A target issued this way is bound to the signed-in person, and only that person can submit it.

**Removing test meetings.** The portal's trash icon only hides a meeting in that browser. To remove a meeting from the shared store, use the operator script, which dry-runs unless `--apply` is given, backs up the stored document to `.local/run/`, refuses meetings still queued or working, and leaves a tombstone so no warm process can write the meeting back:

```bash
.venv/bin/python scripts/purge_meetings.py --bucket axion-meeting-staging-artifacts --key state/meetings.json <id> [<id> ...]
.venv/bin/python scripts/purge_meetings.py --bucket axion-meeting-staging-artifacts --key state/meetings.json --apply <id> [<id> ...]
```

**Long meetings.** The worker Lambda stops at 900 s. The deployed worker Lambda has the long-job task configured, so it hands each meeting to a one-off Fargate task running `task_runner.py`. If that task cannot start, the worker Lambda runs the analysis itself. The queue redelivers (16 minute visibility, 8 receives, then the dead-letter queue) when the handler raises.

## Images

The three repositories are mutable and keep the last 10 images. Lambda functions pull tag `staging`. Images must be `linux/arm64`.

| Repository | Image |
| --- | --- |
| `axion-meeting-staging-api` | API Lambda, port 8080, `GET /health` returns 200 |
| `axion-meeting-staging-web` | Portal Lambda |
| `axion-meeting-staging-worker` | Worker Lambda, the long-job Fargate task, and the chart sandbox task |

Ship a change with the Lambda commands in [Current deployment](#current-deployment-lambda-nothing-always-on). Do not update ECS services.

## Network

| Subnet | CIDR | Use |
| --- | --- | --- |
| public, AZ 1 | `10.50.0.0/24` | Public subnet |
| public, AZ 2 | `10.50.1.0/24` | Public subnet |
| private, AZ 1 | `10.50.2.0/24` | Isolated private subnet |
| private, AZ 2 | `10.50.3.0/24` | Isolated private subnet |

The VPC has no NAT gateway. An S3 gateway endpoint is attached to the private route tables. CloudFront terminates HTTPS and routes `/mcp`, `/v1`, `/health`, `/warmup`, and `/.well-known` to the API Lambda. Everything else goes to the portal Lambda.

- CloudFront Domain: `d13b140h08qjom.cloudfront.net`
- Staging origin: `https://d13b140h08qjom.cloudfront.net`

## Compute

Lambda functions `axion-meeting-staging-api`, `axion-meeting-staging-web`, and `axion-meeting-staging-worker` run behind CloudFront. The ECS cluster `axion-meeting-staging` is retained for one-off Fargate tasks: a configured meeting analysis and the chart sandbox. There is no always-on ECS service.

The worker Lambda hands each configured meeting to a one-off Fargate task running `task_runner.py`. If that task cannot start, the worker Lambda runs the analysis itself. The chart task uses the worker image and the sandbox task role.

## Data

On-demand DynamoDB, AWS-managed encryption, retained if the stack is deleted. Jobs, checkpoints, and audit use partition key `job_id`. Keys uses partition key `key_id`. Checkpoints sort key `checkpoint_id`. Audit sort key `event_id`.

| Table | Name |
| --- | --- |
| Jobs | `axion-meeting-staging-jobs` |
| Checkpoints | `axion-meeting-staging-checkpoints` |
| Audit | `axion-meeting-staging-audit` |
| Keys | `axion-meeting-staging-keys` |

S3, Block Public Access, TLS required, bucket-owner enforced, SSE-S3, retained on delete. No public read. The API role signs uploads and downloads; objects are not anonymous.

| Bucket | Name |
| --- | --- |
| Media | `axion-meeting-staging-media` |
| Artifacts | `axion-meeting-staging-artifacts` |
| Access logs | `axion-meeting-staging-logs` |

Server access logs for media and artifacts go to the logs bucket and expire after 90 days. Unfinished multipart uploads abort after 7 days. Objects under `derivatives/` on media and artifacts move to Standard-Infrequent Access after 30 days. S3 does not transition objects smaller than 128 KB. Originals must not use the `derivatives/` prefix.

`sandbox/` on the artifacts bucket is the chart prefix. CORS allows `http://localhost:3000`. `ETag` is exposed for multipart completion.

Partner OAuth material is the Secrets Manager secret `axion-meeting-staging/partner`. CloudFormation generates the value at deploy time. It is not in the template and not in this document. It is not written to DynamoDB.

## Auth

Cognito user pool `axion-meeting-staging` is the OAuth 2.1 authorization server for the MCP resource. Self-service sign-up is off. An operator creates users. MFA is optional TOTP.

The portal client has no secret, so Cognito requires PKCE (`S256`) on the authorization-code grant. Whitelisted callback URLs:
- `http://localhost:3000/callback`
- `https://chatgpt.com/aip/oauth/callback`
- `https://chat.openai.com/aip/oauth/callback`

Logout `http://localhost:3000/`. Scope `quotient/mcp`, plus `openid` and `email`.

Hosted UI domain prefix `axion-meeting-staging` (the prefix is global; if it is taken, change `PREFIX` before deploy):

- Authorize: `https://axion-meeting-staging.auth.ap-southeast-2.amazoncognito.com/oauth2/authorize`
- Token: `https://axion-meeting-staging.auth.ap-southeast-2.amazoncognito.com/oauth2/token`
- Issuer: `https://cognito-idp.ap-southeast-2.amazonaws.com/<user pool id>`

The RFC 8707 resource indicator is the CloudFront MCP URL, `https://d13b140h08qjom.cloudfront.net/mcp`, passed to the API as `MCP_RESOURCE_URL`. The API publishes protected-resource metadata for protocol `2025-11-25` with that resource, the Cognito issuer as the authorization server, and scope `quotient/mcp`.

## Workflow

Standard state machine `axion-meeting-staging`. Input is `{"job_id":"<id>"}`. Each stage sends one SQS message and waits for the task token. Heartbeat timeout is 5 minutes. Each stage times out after 3 hours. The execution times out after 24 hours. Parallel results are discarded so the next state still has `job_id`. Error logs omit execution data.

Order: `media`, then `sonic` and `pegasus` together, then the ten council stages together (`decision`, `commitment`, `temporal`, `stakeholder`, `cross_modal`, `documentary`, `risk`, `gap`, `dependency`, `question`), then `exports`. Application code in `apps/` does not start this state machine. The implemented analysis path is a configured meeting on a one-off Fargate task, or the worker Lambda if that task cannot start.

Message body:

```json
{"job_id": "<id>", "stage": "<stage>", "task_token": "<token>"}
```

Queue `axion-meeting-staging-work`. Eight receives, then `axion-meeting-staging-dlq`. Visibility is 16 minutes.

## IAM

| Role | What it can do |
| --- | --- |
| `axion-meeting-staging-api` | Tables, presign on media and artifacts, read the partner, NIM and Fish secrets. Writes under `sandbox/` and all Bedrock calls are denied. |
| `axion-meeting-staging-worker` | Tables, media and artifacts, read the NIM and Fish secrets, consume the queue, start the long-job Fargate task, run the sandbox task, invoke Claude Haiku on Bedrock for video frames. Every other Bedrock resource is denied. |
| `axion-meeting-staging-sandbox` | Get and put objects under `artifacts/sandbox/` only. Bedrock, DynamoDB, Step Functions, SQS, and Secrets Manager are denied. Any other S3 action is denied. |
| `axion-meeting-staging-exec` | ECR pull for the three repositories, and log streams for the retained Fargate tasks. |

Analysis uses NVIDIA NIM and Fish Audio. The one Bedrock use, allowed by the owner on 30 December 2026, is Claude Haiku reading video frames that NIM cannot (`QUOTIENT_BEDROCK_FRAMES=1` on the worker). Only the worker role may invoke it; the API and sandbox roles carry an explicit deny on `bedrock:*`. Amazon Sonic and a live Pegasus scan are not started.

## Budget

Two cost budgets notify the SNS topic `axion-meeting-staging-billing` when actual spend is over 100 percent. Both filter on cost-allocation tag `Project=axion-meeting-staging` (`user:Project$axion-meeting-staging`).

| Budget | Limit |
| --- | --- |
| `axion-meeting-staging-daily` | 25 USD per day |
| `axion-meeting-staging-monthly` | 200 USD per month |

Activate the `Project` tag as a cost allocation tag in the payer billing console. Until it is active, the filter matches nothing and the alarms do not see charges. Activation can take about a day.

Idle staging sleeps at zero Lambda concurrency. There is no NAT gateway, load balancer, or always-on API Lambda. The alarms do not change model output limits.

CloudWatch log groups `/axion-meeting-staging/{api,web,worker,sandbox,states}` retain events for 30 days.

## Retain

Deleting the stack retains the three buckets, four tables, user pool, partner secret, and the three ECR repositories. Those names must be removed by hand before a recreate. Log groups, queues, the cluster, and the state machine are deleted with the stack.

To create or rotate the Fish secret from the keys in `.env`, run `python3 scripts/put_fish_secret.py` while signed in to the staging account. Keys go to the AWS CLI on standard input and are never printed.
