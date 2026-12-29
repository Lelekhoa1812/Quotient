"""Docs name the current free-provider defaults."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_docs_name_nim_and_fish_as_the_unset_defaults():
    routing = (ROOT / "docs" / "model-routing.md").read_text()
    readme = (ROOT / "README.md").read_text()
    local = (ROOT / "docs" / "local-development.md").read_text()
    mcp = (ROOT / "MCP.md").read_text()
    architecture = (ROOT / "docs" / "architecture" / "ARCHITECTURE.md").read_text()
    assert "unset = NIM" in routing
    assert "unset = Fish" in routing
    assert "unset = Bedrock" not in routing
    assert "unset = Sonic" not in routing
    assert "Transcribe with Fish Audio or ElevenLabs" in readme
    assert "Transcribe with Sonic, Fish Audio or ElevenLabs" not in readme
    assert "needs valid AWS credentials for the whole run" not in readme
    assert "needs valid AWS credentials the whole time" not in local
    assert "the worker uses that chain for Bedrock" not in local
    assert "uses the machine's AWS credentials for model calls" not in mcp
    assert "NVIDIA NIM" in architecture and "Fish Audio" in architecture
    assert "Amazon Bedrock (Nova Sonic, Claude Haiku 5.5 for both reasoning roles, Pegasus)" not in architecture


def test_architecture_diagrams_name_nim_and_fish_as_the_live_model_services():
    master = (ROOT / "docs" / "architecture" / "diagrams" / "01-master-system.mmd").read_text()
    pipeline = (ROOT / "docs" / "architecture" / "diagrams" / "03-worker-pipeline.mmd").read_text()
    assert "NVIDIA NIM" in master
    assert "Fish Audio" in master
    assert "Nova Sonic" not in master
    assert "Pegasus" not in master
    assert "Fish Audio" in pipeline or "FishClient" in pipeline
    assert "SonicClient.transcribe" not in pipeline
    assert "PegasusClient.analyze" not in pipeline
    assert "parallel: Sonic Pegasus" not in pipeline


def test_execution_traces_t3_names_open_source_and_local_disk_then_object_storage():
    traces = (ROOT / "docs" / "architecture" / "EXECUTION_TRACES.md").read_text()
    t3 = traces.split("## Trace T3", 1)[1].split("## Trace T4", 1)[0]
    ingest = (ROOT / "apps" / "worker" / "loop" / "ingest.py").read_text()
    assert "loop/ingest.resolve_object" not in t3
    assert "open_source" in t3
    assert "local disk" in t3
    assert "MinIO or AWS" in t3
    assert "def open_source" in ingest


def test_execution_traces_do_not_claim_readme_says_process_memory():
    traces = (ROOT / "docs" / "architecture" / "EXECUTION_TRACES.md").read_text()
    readme = (ROOT / "README.md").read_text()
    t10 = traces.split("## Trace T10", 1)[1]
    assert "Meeting state in API process, not DynamoDB" not in t10
    assert "Meeting state in API process memory" not in t10
    assert ".local/run/meetings.json" in t10
    assert "state/meetings.json" in t10
    assert ".local/run/meetings.json" in readme
    assert "state/meetings.json" in readme


def test_execution_traces_do_not_claim_live_sonic_or_pegasus_stages():
    traces = (ROOT / "docs" / "architecture" / "EXECUTION_TRACES.md").read_text()
    assert "FishClient" in traces or "Fish Audio" in traces
    assert "FrameReader" in traces or "frames" in traces
    assert "SonicClient.transcribe" not in traces
    assert "PegasusClient.analyze" not in traces
    assert "parallel Sonic, Pegasus" not in traces


def test_readme_status_does_not_claim_quotient_is_not_deployed():
    readme = (ROOT / "README.md").read_text()
    status = readme.split("**Status: pre-release.**", 1)[1].split("\n", 1)[0]
    assert "It is not deployed" not in status
    assert "staging" in status.lower()
    assert "not yet ready for production" in status
    assert "The AWS staging stack is deployed in Sydney." in readme


def test_readme_does_not_require_bedrock_credentials_for_a_local_run():
    readme = (ROOT / "README.md").read_text()
    assert "NVIDIA_NIM_API_KEY" in readme
    assert "FISH_AUDIO_API_KEY" in readme
    assert "You also need AWS credentials with Amazon Bedrock access" not in readme
    assert "Credentials for Amazon Bedrock" not in readme
    assert "media, Sonic transcription" not in readme
    assert "Speech transcription when Sonic is chosen" not in readme
    assert "Visual analysis (Pegasus)" not in readme
    assert "AWS credentials expired or lack Bedrock access" not in readme


def test_local_development_does_not_claim_settings_models_are_read_only():
    local = (ROOT / "docs" / "local-development.md").read_text()
    assert "Choose the text analysis family" in local or "choose the text analysis family" in local
    assert "the model and region values are fixed by" not in local
    assert "shown read-only" not in local
    assert "if the sign-in has lapsed" not in local
    assert "Check the key in Settings" in local


def test_env_example_names_nim_and_fish_as_the_local_keys():
    example = (ROOT / ".env.example").read_text()
    assert "NVIDIA_NIM_API_KEY_1=" in example
    assert "FISH_AUDIO_API_KEY_1=" in example
    assert "Amazon Bedrock bearer token" not in example
    assert "amazon.nova-2-5-sonic" not in example
    assert "twelvelabs.pegasus" not in example
    assert "claude-haiku" not in example
    assert "With at least one, Settings -> Models can switch the text analysis to NIM" not in example


def test_model_routing_does_not_claim_frame_reading_uses_bedrock_otherwise():
    routing = (ROOT / "docs" / "model-routing.md").read_text()
    assert "NIM Super VL" in routing
    assert "OpenRouter Super VL" in routing
    assert "and Bedrock otherwise" not in routing


def test_storage_header_does_not_claim_local_uploads_always_use_a_signed_object_storage_put():
    storage = (ROOT / "apps" / "worker" / "media" / "storage.py").read_text()
    header = storage.split("from __future__", 1)[0]
    assert "uploads straight to object storage with a" not in header
    assert "writes the file to disk" in header
    assert "short-lived signed PUT" in header


def test_mcp_jobs_comments_do_not_claim_the_portal_asks_for_a_signed_upload_first():
    jobs = (ROOT / "apps" / "api" / "quotient" / "mcp" / "jobs.py").read_text()
    assert "asks for a signed upload first" not in jobs
    assert "asks for an upload target first" in jobs
    assert "writes the file to disk" in jobs


def test_storage_comments_do_not_call_the_local_upload_cap_or_reuse_a_signed_put():
    storage = (ROOT / "apps" / "worker" / "media" / "storage.py").read_text()
    assert "single signed PUT limit" not in storage
    assert "signed upload URL stays valid" not in storage
    assert "upload cap" in storage
    assert "upload URL stays valid" in storage


def test_next_steps_does_not_claim_particle_can_read_frames_while_vision_is_down():
    steps = (ROOT / "docs" / "next-steps.md").read_text()
    assert "Particle can read frames" not in steps
    # Bugs vs Fixes
    # Bug: Next steps still said a confirming run waits until schema reads stay up after two consecutive Particle Kollab frame schema reads validated. The locked confirming submit is NIM plus Fish, and NIM-path vision is still down.
    # Fix: Require the confirming-run sentence to wait until NIM-path vision schema reads stay up.
    assert "A confirming run waits until schema reads stay up" not in steps
    assert "A confirming run waits until NIM-path vision schema reads stay up" in steps


def test_partner_contracts_do_not_name_the_retired_staging_load_balancer():
    mcp = (ROOT / "MCP.md").read_text()
    api = (ROOT / "API.md").read_text()
    origin = (ROOT / "apps" / "web" / "lib" / "origin.ts").read_text()
    mcp_page = (ROOT / "apps" / "web" / "components" / "mcp.tsx").read_text()
    api_page = (ROOT / "apps" / "web" / "components" / "guide.tsx").read_text()
    alb = "axion-meeting-staging-315925467.ap-southeast-2.elb.amazonaws.com"
    assert alb not in mcp
    assert alb not in api
    assert alb not in origin
    assert "Direct ALB endpoint" not in mcp_page
    assert "Direct ALB origin" not in api_page
    assert "deployed load balancer" not in api
    settings = (ROOT / "apps" / "web" / "components" / "settings.tsx").read_text()
    assert "deployed load balancer" not in settings
    assert "https://d13b140h08qjom.cloudfront.net" in mcp
    assert "https://d13b140h08qjom.cloudfront.net" in api


def test_staging_and_vpc_do_not_claim_a_state_machine_start_or_one_nat():
    staging = (ROOT / "docs" / "staging.md").read_text()
    vpc = (ROOT / "infra" / "cdk" / "network" / "vpc.py").read_text()
    compute = (ROOT / "infra" / "cdk" / "compute" / "__init__.py").read_text()
    assert "manual start of the state machine" not in staging
    assert "Lambda worker" in staging or "one-off Fargate" in staging
    assert "One NAT" not in vpc
    assert "nat_gateways=0" in vpc
    assert "no NAT" in vpc.lower() or "No NAT" in vpc
    assert "Staging Fargate constructs" not in compute
    assert "Lambda" in compute


def test_staging_doc_does_not_instruct_retired_ecs_or_alb_updates():
    staging = (ROOT / "docs" / "staging.md").read_text()
    assert "ecs update-service" not in staging
    assert "fully operational" not in staging
    assert "MCP URL on the load balancer" not in staging
    assert "axion-meeting-staging-315925467.ap-southeast-2.elb.amazonaws.com" not in staging
    assert "Idle staging is the NAT gateway" not in staging
    assert "both ECR repositories" not in staging
    assert "three tables" not in staging
    assert "Lambda" in staging
    assert "CloudFront" in staging
    assert "axion-meeting-staging-keys" in staging
    assert "axion-meeting-staging-web" in staging


def test_cognito_and_stack_description_name_cloudfront_not_the_retired_load_balancer():
    pool = (ROOT / "infra" / "cdk" / "auth" / "pool.py").read_text()
    app = (ROOT / "infra" / "cdk" / "app.py").read_text()
    cluster = (ROOT / "infra" / "cdk" / "compute" / "cluster.py").read_text()
    assert "cloudfront_mcp_url" in cluster
    assert "MCP URL on the ALB" not in pool
    assert "CloudFront" in pool
    description = app.split("description=(", 1)[1].split(")", 1)[0]
    assert "Fargate" not in description
    assert "Lambda" in description
    assert "CloudFront" in description


def test_architecture_gaps_g7_does_not_claim_staging_is_alb_http():
    gaps = (ROOT / "docs" / "architecture" / "ARCHITECTURE_GAPS.md").read_text()
    g7 = gaps.split("## G7", 1)[1].split("## G8", 1)[0]
    cluster = (ROOT / "infra" / "cdk" / "compute" / "cluster.py").read_text()
    assert "ApplicationLoadBalancer" not in cluster
    assert "REDIRECT_TO_HTTPS" in cluster
    assert "ALB HTTP port 80" not in g7
    assert "CloudFront" in g7
    assert "HTTPS" in g7


def test_docs_name_staging_as_lambda_behind_cloudfront():
    architecture = (ROOT / "docs" / "architecture" / "ARCHITECTURE.md").read_text()
    gaps = (ROOT / "docs" / "architecture" / "ARCHITECTURE_GAPS.md").read_text()
    inventory = (ROOT / "docs" / "architecture" / "COMPONENT_INVENTORY.md").read_text()
    traces = (ROOT / "docs" / "architecture" / "EXECUTION_TRACES.md").read_text()
    master = (ROOT / "docs" / "architecture" / "diagrams" / "01-master-system.mmd").read_text()
    infra = (ROOT / "docs" / "architecture" / "diagrams" / "10-infra-staging.mmd").read_text()
    readme = (ROOT / "README.md").read_text()
    cluster = (ROOT / "infra" / "cdk" / "compute" / "cluster.py").read_text()
    t10 = traces.split("## Trace T10", 1)[1]
    deploy = readme.split("## Deployment", 1)[1].split("## Quality evidence", 1)[0]
    assert "Lambda functions with Function URLs behind CloudFront" in cluster
    assert "ECS (api/web/worker)" not in architecture
    assert "no deploy in repo" not in architecture
    assert "Lambda" in architecture and "CloudFront" in architecture
    assert "separate ECS service in CDK" not in architecture
    assert "application load balancer" not in deploy
    assert "Lambda" in deploy and "CloudFront" in deploy
    assert "ECS Fargate" not in master
    assert "Lambda" in master and "CloudFront" in master
    assert "MeetingCompute ECS" not in infra
    assert 'ALB["ALB :80"]' not in infra
    assert "CloudFront" in infra
    assert "Staging ECS" not in t10
    assert "ALB routes" not in t10
    assert "CloudFront" in t10
    assert "| ECS cluster |" not in inventory
    assert "Lambda" in inventory
    assert "Distinct `worker` service scaled on queue depth" not in gaps
    assert "lambda_runner.handler" in gaps


def test_next_steps_blocking_paragraph_names_nim_super_vl_vision_as_503():
    steps = (ROOT / "docs" / "next-steps.md").read_text()
    blocking = steps.split("## What is blocking", 1)[1].split("## The confirming run", 1)[0]
    confirming = steps.split("## The confirming run", 1)[1].split("## How to score it", 1)[0]
    # Bugs vs Fixes
    # Bug: The blocking paragraph can keep an older Super VL vision key split after a later probe returns 503 on every NIM key.
    # Fix: Require the latest result: HTTP 503 on keys 1-7.
    assert "429/503" not in blocking
    assert "NIM Super VL vision is 503," not in blocking
    assert "NIM Super VL vision is 503," not in confirming
    assert "NIM Super VL vision is 503." not in blocking
    assert "NIM Super VL vision is 503." not in confirming
    assert "NIM Super VL vision is 429 on key 1 and 503 on keys 2-7" not in blocking
    assert "NIM Super VL vision is 429 on key 1 and 503 on keys 2-7" not in confirming
    assert "NIM Super VL vision is 429 on keys 1-4 and 503 on keys 5-7" not in blocking
    assert "NIM Super VL vision is 429 on keys 1-4 and 503 on keys 5-7" not in confirming
    assert "NIM Super VL vision is 429 on keys 1-3 and 503 on keys 4-7" not in blocking
    assert "NIM Super VL vision is 429 on keys 1-3 and 503 on keys 4-7" not in confirming
    assert "NIM Super VL vision is 429 on keys 1-2 and 6 and 503 on keys 3-5 and 7" not in blocking
    assert "NIM Super VL vision is 429 on keys 1-2 and 6 and 503 on keys 3-5 and 7" not in confirming
    assert "NIM Super VL vision is 429 on keys 1-3 and 5-7 and 503 on key 4" not in blocking
    assert "NIM Super VL vision is 429 on keys 1-3 and 5-7 and 503 on key 4" not in confirming
    assert "NIM Super VL vision is 429 on keys 2, 3, and 5 and 503 on keys 1, 4, 6, and 7" not in blocking
    assert "NIM Super VL vision is 429 on keys 2, 3, and 5 and 503 on keys 1, 4, 6, and 7" not in confirming
    assert "NIM Super VL vision is 429 on keys 5 and 6 and 503 on keys 1, 2, 3, 4, and 7" not in blocking
    assert "NIM Super VL vision is 429 on keys 5 and 6 and 503 on keys 1, 2, 3, 4, and 7" not in confirming
    assert "NIM Super VL vision is 429 on key 3 and 503 on keys 1, 2, 4, 5, 6, and 7" not in blocking
    assert "NIM Super VL vision is 429 on key 3 and 503 on keys 1, 2, 4, 5, 6, and 7" not in confirming
    assert "NIM Super VL vision is 503 on keys 1-7" in blocking
    assert "NIM Super VL vision is 503 on keys 1-7" in confirming
    # Bugs vs Fixes
    # Bug: Next steps can keep an all-key Nano Omni schema timeout after later probes validate schema and vision times out.
    # Fix: Require schema validated on keys 1-7 and vision timed out on keys 1-7.
    assert "Nano Omni schema timed out on keys 1-7" not in blocking
    assert "Nano Omni schema timed out on keys 1-7" not in confirming
    assert "Nano Omni schema timed out," not in blocking
    assert "Nano Omni schema timed out," not in confirming
    assert "Nano Omni schema timed out on keys 1-4 and 6-7 and failed to connect on key 5" not in blocking
    assert "Nano Omni schema timed out on keys 1-4 and 6-7 and failed to connect on key 5" not in confirming
    assert "two consecutive Nano Omni schema reads validated on keys 1-7" in blocking
    assert "two consecutive Nano Omni schema reads validated on keys 1-7" in confirming
    assert "Nano Omni vision timed out on keys 1-7" in blocking
    assert "Nano Omni vision timed out on keys 1-7" in confirming
    assert "OpenRouter Super VL and Particle are returning HTTP 429" not in blocking
    assert "OpenRouter Super VL and Particle are returning HTTP 429" not in confirming
    assert "OpenRouter Super VL vision is 503" in blocking
    assert "Particle" in blocking
    assert "429" in blocking
    assert "until a free vision model reads an image" not in blocking
    assert "until a free vision model reads an image" not in confirming
    # Bugs vs Fixes
    # Bug: The blocking and confirming-run paragraphs still waited until schema reads stay up after Particle Kollab schema reads validated twice, while NIM-path vision stayed down.
    # Fix: Require those paragraphs to wait until NIM-path vision schema reads stay up.
    assert "until schema reads stay up" not in blocking
    assert "until schema reads stay up" not in confirming
    assert "NIM-path vision schema reads stay up" in blocking
    assert "NIM-path vision schema reads stay up" in confirming
    assert "NIM Super VL text is 429" not in blocking
    assert "NIM Super VL text is 429" not in confirming
    assert "NIM Super VL text is 200," not in blocking
    assert "NIM Super VL text is 200," not in confirming
    assert "NIM Super VL text is 200 on key 5 and 429 on keys 1-4 and 6-7" not in blocking
    assert "NIM Super VL text is 200 on key 5 and 429 on keys 1-4 and 6-7" not in confirming
    assert "NIM Super VL text is 200 on keys 1-2 and 4-7 and 429 on key 3" not in blocking
    assert "NIM Super VL text is 200 on keys 1-2 and 4-7 and 429 on key 3" not in confirming
    # Bugs vs Fixes
    # Bug: The blocking paragraph can keep an older Super VL text key split after later probes return 200 on every NIM key.
    # Fix: Require the latest all-key 200 text result.
    assert "NIM Super VL text is 200 on keys 2-7 and 429 on key 1" not in blocking
    assert "NIM Super VL text is 200 on keys 2-7 and 429 on key 1" not in confirming
    assert "NIM Super VL text is 200 on keys 1-7" in blocking
    assert "NIM Super VL text is 200 on keys 1-7" in confirming
    assert "OpenRouter Super VL vision is 503" in confirming
    assert "Particle Kollab frame schema reads returned HTTP 429" not in blocking
    assert "Particle Kollab frame schema reads returned HTTP 429" not in confirming
    assert "one schema read validated" not in blocking
    assert "one schema read validated" not in confirming
    assert "the next Particle Kollab frame schema read returned HTTP 429" not in blocking
    assert "the next Particle Kollab frame schema read returned HTTP 429" not in confirming
    assert "two consecutive Particle Kollab frame schema reads validated" in blocking
    assert "two consecutive Particle Kollab frame schema reads validated" in confirming


def test_ingest_comments_do_not_claim_a_missing_local_file_is_copied_from_the_media_bucket():
    ingest = (ROOT / "apps" / "worker" / "loop" / "ingest.py").read_text()
    port = (ROOT / "apps" / "worker" / "quotient" / "port.py").read_text()
    assert "from the media bucket into a temporary directory" not in ingest
    assert "copied from the media bucket" not in port
    assert "local disk" in ingest
    assert "MinIO or AWS" in ingest
    assert "local disk" in port
    assert "MinIO or AWS" in port


def test_upload_cap_comments_do_not_claim_only_a_signed_put_can_exceed_content_length():
    ingest = (ROOT / "apps" / "worker" / "loop" / "ingest.py").read_text()
    api_port = (ROOT / "apps" / "api" / "quotient" / "worker" / "port.py").read_text()
    worker_port = (ROOT / "apps" / "worker" / "quotient" / "port.py").read_text()
    assert "The signed PUT does not bind Content-Length" not in ingest
    assert "A signed PUT does not bind Content-Length" not in api_port
    assert "signed PUT could land a file larger" not in worker_port
    assert "upload PUT does not bind Content-Length" in ingest
    assert "upload PUT does not bind Content-Length" in api_port
    assert "upload PUT could land a file larger" in worker_port


def test_model_routing_names_particle_as_the_openrouter_frame_fallback():
    routing = (ROOT / "docs" / "model-routing.md").read_text()
    provider = (ROOT / "apps" / "worker" / "bedrock" / "provider.py").read_text()
    assert "OpenRouter frames fall back to Particle" in routing
    assert 'return "particle-ai/particle-1:free"' in provider


def test_model_routing_says_a_429_waits_and_each_model_keeps_its_own_window():
    routing = (ROOT / "docs" / "model-routing.md").read_text()
    chat = (ROOT / "apps" / "worker" / "bedrock" / "chat.py").read_text()
    assert "wait and retry for up to ten minutes" in routing
    assert "Each model gets its own wait window" in routing
    assert "MAX_WAIT_SECONDS = 420" in chat


def test_start_local_requires_nim_and_fish_keys_not_bedrock_names():
    script = (ROOT / "scripts" / "start-local.sh").read_text()
    traces = (ROOT / "docs" / "architecture" / "EXECUTION_TRACES.md").read_text()
    readme = (ROOT / "README.md").read_text()
    start = script.split("REQUIRED_NAMES=(", 1)[1].split(")", 1)[0]
    assert "NVIDIA_NIM_API_KEY_1" in start
    assert "FISH_AUDIO_API_KEY_1" in start
    assert "AWS_BEDROCK_API_KEY" not in start
    assert "AWS_BEDROCK_TRANSCRIBE" not in start
    assert "require Bedrock env names" not in traces
    assert "| `AWS_BEDROCK_API_KEY` | Yes |" not in readme


def test_mcp_contract_does_not_claim_video_transcript_is_only_pegasus_observations():
    mcp = (ROOT / "MCP.md").read_text()
    tools = (ROOT / "apps" / "api" / "quotient" / "mcp" / "tools.py").read_text()
    assert "`raw_transcript.video` joins screen text when screens are stored" in mcp
    assert "Pegasus observation statements" not in mcp
    assert "Pegasus observation statements" not in tools


def test_next_steps_does_not_claim_every_pipeline_run_fails_on_sonic():
    text = (ROOT / "docs" / "next-steps.md").read_text()
    assert "NVIDIA NIM" in text
    assert "Fish Audio" in text
    assert "Every pipeline run fails at the first model call with `sonic HTTP 403`" not in text
    assert "When that returns no `BedrockBudgetHardCapDeny`, model calls work again." not in text
    assert "/Users/liamle/Downloads/Axion/meeting" not in text
    assert "start-local-minio.sh" not in text


def test_component_inventory_names_local_disk_storage_helpers():
    text = (ROOT / "docs" / "architecture" / "COMPONENT_INVENTORY.md").read_text()
    assert "| Storage / S3 |" not in text
    assert "local_disk_mode" in text
    assert "local_object_path" in text
    assert "presign" in text


def test_component_inventory_names_fish_and_nim_not_live_sonic_or_pegasus():
    text = (ROOT / "docs" / "architecture" / "COMPONENT_INVENTORY.md").read_text()
    assert "FishClient" in text
    assert "NimTransport" in text
    assert "| Sonic client | `apps/worker/sonic/client.py` | `SonicClient.transcribe` | D03 | Implemented |" not in text
    assert "| Pegasus client | `apps/worker/pegasus/client.py` | `PegasusClient.analyze` | D03 | Implemented |" not in text


def test_next_steps_scoring_does_not_require_a_haiku_evaluator():
    text = (ROOT / "docs" / "next-steps.md").read_text()
    scoring = text.split("## How to score it", 1)[1].split("## ", 1)[0]
    assert "NVIDIA NIM" in scoring
    assert "Haiku evaluator" not in scoring


def test_model_routing_title_does_not_lead_with_aws_bedrock():
    routing = (ROOT / "docs" / "model-routing.md").read_text()
    title = routing.splitlines()[0]
    assert title.startswith("# Model routing:")
    assert "NVIDIA NIM" in title
    assert "Fish Audio" in title
    assert "AWS Bedrock" not in title


def test_architecture_preservation_ledger_names_the_current_git_baseline():
    import subprocess

    architecture = (ROOT / "docs" / "architecture" / "ARCHITECTURE.md").read_text()
    gaps = (ROOT / "docs" / "architecture" / "ARCHITECTURE_GAPS.md").read_text()
    branch = subprocess.check_output(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT, text=True
    ).strip()
    head = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True
    ).strip()
    # Bugs vs Fixes
    # Bug: A baseline commit cannot contain its own hash, so the next HEAD no longer matches the hash the commit recorded.
    # Fix: Accept the current HEAD or its parent. An older hash still fails.
    parent = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD^"], cwd=ROOT, text=True
    ).strip()
    dirty = bool(
        subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).strip()
    )
    ledger = architecture.split("## Preservation ledger (baseline)", 1)[1].split("## ", 1)[0]
    intro = architecture.splitlines()[2]
    assert "quotient/walkaway-digest-and-hardening" not in architecture
    assert "648c9ed" not in architecture
    assert branch in ledger
    assert head in ledger or parent in ledger
    assert head in intro or parent in intro
    dirty_row = next(line for line in ledger.splitlines() if line.startswith("| Dirty files |"))
    if dirty:
        assert "none at documentation time" not in dirty_row
        # Bugs vs Fixes
        # Bug: The preservation test looked for "dirty" anywhere in the ledger, so a HEAD commit message could hide a clean Dirty files row.
        # Fix: Read the Dirty files row. Baseline doc edits may leave that row clean while those files are being written.
        paths = [
            line[3:]
            for line in subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True).splitlines()
            if line.strip()
        ]
        baseline_only = all(
            path.startswith("docs/")
            or path == "tests/api/docs.py"
            or path.startswith("graphify-out/")
            for path in paths
        )
        if not baseline_only:
            # Bugs vs Fixes
            # Bug: The Dirty files label already contains dirty, so a whole-row search cannot fail when the value says the tree is clean.
            # Fix: Read the value cell after the label and require that cell to say dirty.
            dirty_value = dirty_row.split("|")[2].strip().lower()
            assert "dirty" in dirty_value
            assert "working tree is clean" not in dirty_value
    assert "648c9ed" not in gaps
    assert head in gaps or parent in gaps


def test_next_steps_does_not_claim_the_october_branch_is_unpushed():
    import subprocess

    text = (ROOT / "docs" / "next-steps.md").read_text()
    state = text.split("## State of the repository", 1)[1].split("## ", 1)[0]
    branch = subprocess.check_output(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=ROOT, text=True
    ).strip()
    head = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True
    ).strip()
    parent = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD^"], cwd=ROOT, text=True
    ).strip()
    assert "quotient/walkaway-digest-and-hardening" not in state
    assert "not pushed" not in state
    assert "29 commits ahead" not in state
    assert "`main` is unchanged" not in state
    assert "worker 247" not in state
    assert f"`{branch}`" in state
    assert head in state or parent in state


def test_architecture_gaps_g1_does_not_claim_readme_says_process_memory():
    gaps = (ROOT / "docs" / "architecture" / "ARCHITECTURE_GAPS.md").read_text()
    readme = (ROOT / "README.md").read_text()
    g1 = gaps.split("## G1", 1)[1].split("## ", 1)[0]
    assert "Meeting state in API process memory" not in g1
    assert ".local/run/meetings.json" in g1
    assert "state/meetings.json" in g1
    assert "Meeting state in API process memory" not in readme
    assert ".local/run/meetings.json" in readme


def test_mcp_does_not_claim_elicitation_upload_targets_need_object_storage():
    mcp = (ROOT / "MCP.md").read_text()
    assert "When upload storage is configured" not in mcp
    assert "Without object storage (command-line use)" not in mcp
    assert "previous contract holds" not in mcp
    assert "params.upload" in mcp
    assert "writes the file to disk" in mcp


def test_mcp_does_not_claim_submit_meeting_uses_a_multipart_upload():
    mcp = (ROOT / "MCP.md").read_text()
    tools = (ROOT / "apps" / "api" / "quotient" / "mcp" / "tools.py").read_text()
    assert "multipart upload" not in mcp
    assert "multipart upload" not in tools
    assert "upload is still open" in mcp or "upload is not finished" in mcp
    assert "upload is still open" in tools or "upload is not finished" in tools


def test_mcp_does_not_claim_local_uploads_are_signed_object_storage_puts():
    mcp = (ROOT / "MCP.md").read_text()
    tools = (ROOT / "apps" / "api" / "quotient" / "mcp" / "tools.py").read_text()
    assert "signed upload target" not in mcp
    assert "signed upload targets" not in mcp
    assert "Without object storage the tool returns an error." not in mcp
    assert "signed upload target" not in tools
    assert "signed upload targets" not in tools
    assert "upload target" in mcp
    assert "writes the file to disk" in mcp
    assert "signed HTTP PUT" not in mcp
    assert "issues an S3 upload target" not in mcp


def test_master_diagram_names_local_disk_for_media_and_uploads():
    master = (ROOT / "docs" / "architecture" / "diagrams" / "01-master-system.mmd").read_text()
    assert "local disk" in master.lower() or "Local disk" in master
    assert "INGEST --> S3" not in master
    assert "PORT --> S3" not in master
    assert "S3 / MinIO" in master


def test_docs_and_mcp_do_not_claim_local_uploads_live_in_the_media_bucket():
    readme = (ROOT / "README.md").read_text()
    tools = (ROOT / "apps" / "api" / "quotient" / "mcp" / "tools.py").read_text()
    assert "stored in the media bucket under `context/`" not in readme
    assert "Quotient media bucket" not in tools
    assert "writes the file to disk" in readme
    assert "Quotient storage" in tools


def test_execution_traces_do_not_claim_ingest_always_makes_an_s3_derivative_clip():
    traces = (ROOT / "docs" / "architecture" / "EXECUTION_TRACES.md").read_text()
    t5 = traces.split("## Trace T5", 1)[1].split("## ", 1)[0]
    assert "optional S3 derivative clip" not in t5
    assert "local disk" in t5.lower() or "no S3 endpoint" in t5
    assert "MinIO" in t5 or "S3 endpoint" in t5


def test_execution_traces_do_not_claim_local_portal_upload_uses_a_signed_url():
    traces = (ROOT / "docs" / "architecture" / "EXECUTION_TRACES.md").read_text()
    assert "portal PUT to signed URL" not in traces
    assert "writes the file to disk" in traces


def test_api_contract_names_nim_and_fish_as_the_public_job_defaults():
    api = (ROOT / "API.md").read_text()
    # Bugs vs Fixes
    # Bug: The HTTP partner contract never named the analysis families, so a reader could not see that public jobs use NIM and Fish and that Bedrock and Sonic are not offered.
    # Fix: Require API.md to name those defaults and to say Bedrock and Sonic are not offered.
    assert "NVIDIA NIM" in api
    assert "Fish Audio" in api
    assert "Bedrock" in api and "not offered" in api
    assert "Sonic" in api
    send = api.split("## What you send", 1)[1].split("## ", 1)[0]
    receive = api.split("## What you receive", 1)[1].split("## ", 1)[0]
    # Bugs vs Fixes
    # Bug: A finished public job can name a recorded family, but the contract either hid that or let POST accept a family.
    # Fix: Keep POST from accepting model_provider, and require the receive section to name the recorded families.
    assert "model_provider" not in send
    assert "`model_provider`" in receive
    assert "`speech_provider`" in receive
    # Bugs vs Fixes
    # Bug: A public job can store a requested purpose, but the HTTP contract omitted that GET names it.
    # Fix: Require the receive section to name the recorded purpose.
    assert "`purpose`" in receive
    # Bugs vs Fixes
    # Bug: A public job can sit on a meeting that recorded model overrides, but the HTTP contract omitted that GET names them.
    # Fix: Require the receive section to name the recorded model overrides, and keep POST from accepting that field.
    assert "`model_overrides`" in receive
    assert "model_overrides" not in send
    # Bugs vs Fixes
    # Bug: A public job can store requested context names, but the HTTP contract omitted that GET names them.
    # Fix: Require the receive section to name the recorded context names.
    assert "`names`" in receive
    # Bugs vs Fixes
    # Bug: A public job can sit on a meeting that recorded context file items, but the HTTP contract omitted that GET names them.
    # Fix: Require the receive section to name the recorded context file items.
    assert "`items`" in receive


def test_api_contract_does_not_claim_local_uploads_are_signed_bucket_puts():
    api = (ROOT / "API.md").read_text()
    assert "signed `PUT`" not in api
    assert "signed `PUT`s" not in api
    assert "signed URLs" not in api
    assert "job_id and signed PUT" not in api
    assert "already in the bucket" not in api
    assert "writes the file to disk" in api
    assert "upload target" in api


def test_docs_say_local_upload_can_write_the_disk_file():
    readme = (ROOT / "README.md").read_text()
    local = (ROOT / "docs" / "local-development.md").read_text()
    mcp = (ROOT / "MCP.md").read_text()
    assert "issues a signed upload URL" not in readme
    assert "writes the file to disk" in readme
    assert "portal PUTs the recording and any reference files to" in local
    assert "that PUT writes the file to disk" in mcp


def test_docs_say_local_playback_can_stream_the_disk_recording():
    readme = (ROOT / "README.md").read_text()
    local = (ROOT / "docs" / "local-development.md").read_text()
    assert "Playback needs MinIO or an AWS bucket" not in readme
    assert "Playback uses a one-hour MinIO presigned" not in local
    assert "streams the recording from disk" in readme
    assert "streams the recording from disk" in local


def test_cdk_comments_name_lambda_roles_not_an_ecs_only_compose_path():
    roles = (ROOT / "infra" / "cdk" / "identity" / "roles.py").read_text()
    stack = (ROOT / "infra" / "cdk" / "quotient" / "stack.py").read_text()
    gaps = (ROOT / "docs" / "architecture" / "ARCHITECTURE_GAPS.md").read_text()
    assert "Three ECS task roles" not in roles
    assert "Lambda" in roles
    assert "IAM, Fargate, the coarse DAG" not in stack
    assert "Lambda" in stack
    assert "No live staging ECS or Bedrock calls" not in gaps
    assert "Lambda" in gaps


def test_ingest_comments_do_not_claim_sonic_and_pegasus_run_together():
    ingest = (ROOT / "apps" / "worker" / "loop" / "ingest.py").read_text()
    assert "run Sonic and Pegasus together" not in ingest
    assert "Fish" in ingest or "ElevenLabs" in ingest
    assert "frames" in ingest


def test_auth_metadata_comments_name_cloudfront_not_the_retired_load_balancer():
    metadata = (ROOT / "apps" / "api" / "quotient" / "auth" / "metadata.py").read_text()
    assert "browser on the load balancer" not in metadata
    assert "http://<alb>" not in metadata
    assert "CloudFront" in metadata
    assert "ALB_ORIGIN" in metadata


def test_roles_and_idle_do_not_claim_the_meeting_loop_runs_inside_the_api_process():
    roles = (ROOT / "infra" / "cdk" / "identity" / "roles.py").read_text()
    idle = (ROOT / "apps" / "worker" / "idle.py").read_text()
    assert "meeting loop still runs inside the API process" not in roles
    assert "meeting loop still runs inside" not in idle
    assert "Lambda" in roles
    assert "Lambda" in idle or "Fargate" in idle


def test_architecture_gaps_g2_names_the_lambda_worker_not_only_a_local_daemon_thread():
    gaps = (ROOT / "docs" / "architecture" / "ARCHITECTURE_GAPS.md").read_text()
    g2 = gaps.split("## G2", 1)[1].split("## G3", 1)[0]
    assert "daemon thread (local: same process as API)" not in g2
    assert "not evidenced" not in g2
    assert "lambda_runner" in g2
    assert "Lambda" in g2 or "Fargate" in g2


def test_architecture_gaps_g3_names_the_worker_lambda_fallback_not_only_fargate():
    gaps = (ROOT / "docs" / "architecture" / "ARCHITECTURE_GAPS.md").read_text()
    g3 = gaps.split("## G3", 1)[1].split("## G4", 1)[0]
    assert "then starts a one-off Fargate task" not in g3
    assert "lambda_runner" in g3
    assert "worker Lambda" in g3
    assert "port._analyze" in g3


def test_staging_doc_names_the_fargate_handoff_not_a_manual_long_meeting_run():
    staging = (ROOT / "docs" / "staging.md").read_text()
    assert "Treat very long meetings as a manual run" not in staging
    assert "hands a long analysis to a one-off Fargate task" not in staging
    assert "one-off Fargate" in staging
    assert "task_runner.py" in staging
    assert "worker Lambda" in staging


def test_architecture_gaps_g4_does_not_claim_ecs_autoscaling_or_a_stale_staging_doc():
    gaps = (ROOT / "docs" / "architecture" / "ARCHITECTURE_GAPS.md").read_text()
    g4 = gaps.split("## G4", 1)[1].split("## G5", 1)[0]
    assert "Pinned max 1" not in g4
    assert "May say 2" not in g4
    assert "may be stale" not in g4
    assert "no API autoscaling" in g4
    assert "Lambda" in g4
    assert "four tables" in g4.lower() or "Four tables" in g4


def test_architecture_names_the_fargate_handoff_and_worker_lambda_fallback():
    architecture = (ROOT / "docs" / "architecture" / "ARCHITECTURE.md").read_text()
    infra = (ROOT / "docs" / "architecture" / "diagrams" / "10-infra-staging.mmd").read_text()
    assert "one-off Fargate task for long jobs" not in architecture
    assert "one-off Fargate task for long jobs" not in infra
    assert "waits for the stored row and starts a one-off Fargate task running `task_runner.py`" not in architecture
    assert "when the long-job task is configured" in architecture
    assert "port._analyze" in architecture
    assert "Fargate" in architecture
    assert "Fargate" in infra


def test_queue_comments_name_sixteen_minute_visibility_and_the_lambda_worker():
    queue = (ROOT / "infra" / "cdk" / "workflow" / "queue.py").read_text()
    assert "5 minute visibility" not in queue
    assert "scale workers from" not in queue
    assert "desired count" not in queue
    assert "SendTaskSuccess" not in queue
    assert "16 minute" in queue or "16 minutes" in queue
    assert "Lambda" in queue


def test_architecture_gaps_g10_names_idle_keepalive_not_untraced_media_idle():
    gaps = (ROOT / "docs" / "architecture" / "ARCHITECTURE_GAPS.md").read_text()
    g10 = gaps.split("## G10", 1)[1].split("## Validation limitations", 1)[0]
    assert "relationship not fully traced" not in g10
    assert "primary idle handling also in" not in g10
    assert "idle.py" in g10
    assert "Dockerfile" in g10
    assert "media/idle.py" in g10
    assert "visual-idle" in g10 or "visual idle" in g10


def test_staging_docs_and_cluster_name_configured_fargate_not_long_jobs_only():
    gaps = (ROOT / "docs" / "architecture" / "ARCHITECTURE_GAPS.md").read_text()
    g3 = gaps.split("## G3", 1)[1].split("## G4", 1)[0]
    staging = (ROOT / "docs" / "staging.md").read_text()
    cluster = (ROOT / "infra" / "cdk" / "compute" / "cluster.py").read_text()
    assert "one-off Fargate for long jobs" not in g3
    assert "a long analysis and the chart sandbox" not in staging
    assert "long-running batch jobs" not in cluster
    assert "long-running batch execution" not in cluster
    assert "configured meeting" in g3 or "long-job task is configured" in g3
    assert "chart sandbox" in staging
    assert "Fargate" in cluster


def test_worker_dockerfile_does_not_claim_an_ecs_service_stays_at_zero_tasks():
    dockerfile = (ROOT / "apps" / "worker" / "Dockerfile").read_text()
    assert "stays at zero tasks" not in dockerfile
    assert "until the queue has depth" not in dockerfile
    assert "Lambda" in dockerfile
    assert "idle.py" in dockerfile
    assert "Fargate" in dockerfile or "chart sandbox" in dockerfile


def test_api_and_web_dockerfiles_name_lambda_and_cloudfront_not_a_load_balancer():
    api = (ROOT / "apps" / "api" / "Dockerfile").read_text()
    web = (ROOT / "apps" / "web" / "Dockerfile").read_text()
    assert "The API task serves MCP and runs the meeting loop" not in api
    assert "because the load balancer is not on the loopback interface" not in api
    assert "staging load balancer" not in web
    assert "Lambda" in api
    assert "CloudFront" in api or "Lambda adapter" in api
    assert "CloudFront" in web
    assert "Lambda" in web


def test_staging_doc_does_not_claim_a_full_meeting_is_a_manual_long_job_run():
    staging = (ROOT / "docs" / "staging.md").read_text()
    assert "manual long-job run" not in staging
    assert "Fargate task for a long recording" not in staging
    assert "84-minute" in staging
    assert "configured meeting" in staging
    assert "Fargate" in staging


def test_ingest_and_public_jobs_do_not_call_the_api_an_api_task():
    ingest = (ROOT / "apps" / "worker" / "loop" / "ingest.py").read_text()
    jobs = (ROOT / "apps" / "api" / "quotient" / "public" / "jobs.py").read_text()
    assert "The API task" not in ingest
    assert "API task being replaced" not in jobs
    assert "derivatives" in ingest
    assert "API Lambda" in jobs or "API process" in jobs


def test_cluster_and_long_job_tests_name_configured_fargate_not_long_jobs_only():
    cluster = (ROOT / "infra" / "cdk" / "compute" / "cluster.py").read_text()
    long_job = (ROOT / "tests" / "worker" / "test_long_job.py").read_text()
    assert "chart sandbox and long jobs" not in cluster
    assert "Long analyses leave the 15-minute Lambda" not in long_job
    assert "configured meeting" in cluster
    assert "chart sandbox" in cluster
    assert "configured meeting" in long_job or "Fargate" in long_job


def test_execution_traces_t10_names_the_queue_worker_not_local_equivalent_threading():
    traces = (ROOT / "docs" / "architecture" / "EXECUTION_TRACES.md").read_text()
    t10 = traces.split("## Trace T10", 1)[1]
    runner = (ROOT / "apps" / "worker" / "lambda_runner.py").read_text()
    assert "local-equivalent analysis threading" not in t10
    assert "queue-orchestrated worker path are **not** verified" not in t10
    assert "lambda_runner.handler" in t10
    assert "Fargate" in t10
    assert "worker Lambda" in t10
    assert "def handler" in runner
    assert "start_long_job" in runner


def test_architecture_does_not_claim_state_machine_arn_is_injected_into_api_worker_containers():
    architecture = (ROOT / "docs" / "architecture" / "ARCHITECTURE.md").read_text()
    stack = (ROOT / "infra" / "cdk" / "quotient" / "stack.py").read_text()
    assert "API/worker containers" not in architecture
    assert "API Lambda" in architecture
    assert "worker Lambda" in architecture
    assert "worker task" in architecture
    assert 'compute.api_fn.add_environment("STATE_MACHINE_ARN"' in stack
    assert 'compute.worker_fn.add_environment("STATE_MACHINE_ARN"' in stack
    assert 'compute.worker_container.add_environment("STATE_MACHINE_ARN"' in stack


def test_model_routing_evidence_does_not_claim_openrouter_schema_ok():
    routing = (ROOT / "docs" / "model-routing.md").read_text()
    evidence = routing.split("## Evidence", 1)[1].split("## Where the choice lives", 1)[0]
    assert "OpenRouter Super VL and Particle-1 | schema ok" not in evidence
    assert "OpenRouter Super VL" in evidence
    assert "503" in evidence
    assert "Particle" in evidence
    assert "Particle-1 | schema HTTP 429" not in evidence
    assert "one Kollab schema read validated" not in evidence
    assert "the next schema read HTTP 429" not in evidence
    assert "two consecutive Kollab schema reads validated" in evidence
    assert "key 1 HTTP 429; key 2 schema ok" not in evidence
    assert "text HTTP 200;" not in evidence
    assert "text HTTP 200 on key 5 and 429 on keys 1-4 and 6-7" not in evidence
    assert "text HTTP 200 on keys 1-2 and 4-7 and 429 on key 3" not in evidence
    # Bugs vs Fixes
    # Bug: Model-routing evidence can keep an older Super VL text key split after later probes return 200 on every NIM key.
    # Fix: Require the latest all-key 200 Super VL text result in the evidence table.
    assert "text HTTP 200 on keys 2-7 and 429 on key 1" not in evidence
    assert "text HTTP 200 on keys 1-7" in evidence
    # Bugs vs Fixes
    # Bug: Model-routing evidence can keep an older Super VL vision key split after a later probe returns 503 on every NIM key.
    # Fix: Require the latest Super VL vision result in the evidence table.
    assert "vision HTTP 503 |" not in evidence
    assert "vision HTTP 503;" not in evidence
    assert "vision HTTP 429 on key 1 and 503 on keys 2-7" not in evidence
    assert "vision HTTP 429 on keys 1-4 and 503 on keys 5-7" not in evidence
    assert "vision HTTP 429 on keys 1-3 and 503 on keys 4-7" not in evidence
    assert "vision HTTP 429 on keys 1-2 and 6 and 503 on keys 3-5 and 7" not in evidence
    assert "vision HTTP 429 on keys 1-3 and 5-7 and 503 on key 4" not in evidence
    assert "vision HTTP 429 on keys 2, 3, and 5 and 503 on keys 1, 4, 6, and 7" not in evidence
    assert "vision HTTP 429 on keys 5 and 6 and 503 on keys 1, 2, 3, 4, and 7" not in evidence
    assert "vision HTTP 429 on key 3 and 503 on keys 1, 2, 4, 5, 6, and 7" not in evidence
    assert "vision HTTP 503 on keys 1-7" in evidence
    # Bugs vs Fixes
    # Bug: The Nano Omni evidence row can keep an all-key schema timeout after later probes validate schema and vision times out.
    # Fix: Require schema validated on keys 1-7 and vision timed out on keys 1-7.
    assert "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | schema ok" not in evidence
    assert "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | schema timed out |" not in evidence
    assert "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | schema timed out on keys 1-4 and 6-7; key 5 failed to connect" not in evidence
    assert "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | schema timed out on keys 1-7" not in evidence
    assert "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning` | two consecutive schema reads validated on keys 1-7; vision timed out on keys 1-7" in evidence
    # Bugs vs Fixes
    # Bug: The Groq evidence row still named 20b key 3 schema ok after two later probes returned a daily rate limit on keys 3 and 7.
    # Fix: Require the latest Groq result: keys 1-2 and 4-6 restricted, 20b keys 3 and 7 daily rate limited, 120b keys 3 and 7 schema ok.
    assert "keys 3 schema ok; keys 1–2 restricted" not in evidence
    assert "keys 3 schema ok; keys 1-2 restricted" not in evidence
    assert "20b key 3 schema ok and key 7 daily rate limited; 120b keys 3 and 7 schema ok; keys 1-2 and 4-6 restricted" not in evidence
    assert "20b keys 3 and 7 daily rate limited; 120b keys 3 and 7 schema ok; keys 1-2 and 4-6 restricted" in evidence
    # Bugs vs Fixes
    # Bug: The GLM evidence row still said key 7 schema ok after two later probes returned HTTP 200 without a validated schema.
    # Fix: Require the latest GLM result: HTTP 429 on keys 1-6 and key 7 HTTP 200 without a validated schema.
    assert "z-ai/glm-5.3-flash` | schema ok, slower" not in evidence
    assert "z-ai/glm-5.3-flash` | HTTP 429 on keys 1-7" not in evidence
    assert "z-ai/glm-5.3-flash` | HTTP 429 on keys 1-6; key 7 schema ok" not in evidence
    assert "z-ai/glm-5.3-flash` | HTTP 429 on keys 1-6; key 7 HTTP 200 without a validated schema" in evidence
    # Bugs vs Fixes
    # Bug: Inkling and Laguna evidence can omit the latest all-key schema reads after those reads validate on every NIM key.
    # Fix: Require the latest Inkling all-key schema result and Laguna schema ok on keys 1-7.
    assert "thinkingmachines/inkling-2-mini` | schema ok on keys 1-3 and 6-7; HTTP 503 on keys 4 and 5" not in evidence
    assert "thinkingmachines/inkling-2-mini` | schema ok on keys 1-7" in evidence
    assert "poolside/laguna-xs-2.1` | schema ok on keys 1-7" in evidence


def test_staging_doc_does_not_claim_there_is_no_always_on_api_task():
    staging = (ROOT / "docs" / "staging.md").read_text()
    idle = staging.split("Idle staging sleeps", 1)[1].split("CloudWatch log groups", 1)[0]
    assert "always-on API task" not in idle
    assert "API Lambda" in idle
    assert "Lambda concurrency" in staging


def test_next_steps_and_ledger_name_owner_blocked_items():
    steps = (ROOT / "docs" / "next-steps.md").read_text()
    ledger = (ROOT / "docs" / "quality-ledger.md").read_text()
    assert "## Owner-blocked items" in steps
    blocked = steps.split("## Owner-blocked items", 1)[1].split("## ", 1)[0]
    assert "Claim-gated walkaway" in blocked
    assert "Staging Cognito" in blocked
    assert "upload quota" in blocked
    assert "CSP" in blocked
    assert "Owner-blocked items" in ledger
    assert "Claim-gated walkaway" in ledger
    assert "staging Cognito" in ledger or "Staging Cognito" in ledger
    assert "upload quota" in ledger
    assert "CSP" in ledger


def test_architecture_staging_heading_names_deployed_staging_not_partial():
    architecture = (ROOT / "docs" / "architecture" / "ARCHITECTURE.md").read_text()
    staging = architecture.split("## Runtime topologies", 1)[1].split("## Meeting lifecycle", 1)[0]
    assert "### Staging (partial)" not in staging
    assert "### Staging (deployed" in staging
    assert "S3" in staging
    assert "not DynamoDB" in staging
    assert "Lambda" in staging


def test_visual_lens_prompts_include_screens():
    cross = (ROOT / "contracts" / "prompts" / "meeting.lens_cross_modal.v1.yaml").read_text()
    documentary = (ROOT / "contracts" / "prompts" / "meeting.lens_documentary.v1.yaml").read_text()
    decision = (ROOT / "contracts" / "prompts" / "meeting.lens_decision.v1.yaml").read_text()
    assert "    - screens" in cross
    assert "    - screens" in documentary
    assert "    - screens" not in decision
    assert "You see supported claims and the screens" in cross
    assert "You see supported claims and the screens" in documentary


def test_goal_loop_journals_are_gitignored():
    gitignore = (ROOT / ".gitignore").read_text()
    # Bugs vs Fixes
    # Bug: Refine-loop journals live in .goal-loop/, but git still lists that folder as untracked.
    # Fix: Ignore the journal folder so a clean tree is not reported dirty for those files.
    assert ".goal-loop/" in gitignore


def test_architecture_and_next_steps_name_head_f5fa818():
    import subprocess

    architecture = (ROOT / "docs" / "architecture" / "ARCHITECTURE.md").read_text()
    gaps = (ROOT / "docs" / "architecture" / "ARCHITECTURE_GAPS.md").read_text()
    next_steps = (ROOT / "docs" / "next-steps.md").read_text()
    head = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, text=True
    ).strip()
    parent = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD^"], cwd=ROOT, text=True
    ).strip()
    # Bugs vs Fixes
    # Bug: After a later baseline commit, a hardcoded hash test still required the previous HEAD.
    # Fix: Name the current HEAD or its parent. An older hash such as 757182c still fails.
    ledger = architecture.split("## Preservation ledger (baseline)", 1)[1].split("## ", 1)[0]
    intro = architecture.splitlines()[2]
    state = next_steps.split("## State of the repository", 1)[1].split("## ", 1)[0]
    assert head in ledger or parent in ledger
    assert head in intro or parent in intro
    assert head in gaps or parent in gaps
    assert head in state or parent in state
    if head != "757182c" and parent != "757182c":
        assert "`757182c`" not in ledger
        assert "HEAD `757182c`" not in state


def test_architecture_and_next_steps_do_not_claim_committed_docs_and_tests_are_dirty():
    import subprocess

    porcelain = subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT, text=True)
    architecture = (ROOT / "docs" / "architecture" / "ARCHITECTURE.md").read_text()
    next_steps = (ROOT / "docs" / "next-steps.md").read_text()
    ledger = architecture.split("## Preservation ledger (baseline)", 1)[1].split("## ", 1)[0]
    state = next_steps.split("## State of the repository", 1)[1].split("## ", 1)[0]
    # Bugs vs Fixes
    # Bug: After the cancel-wait and baseline commit, the tree no longer had dirty docs or tests, but those docs still said they were dirty.
    # Fix: Ignore this docs test file and the graph query stamp. If no other docs or tests paths are dirty, those docs must not claim docs and tests are dirty.
    paths = [line[3:] for line in porcelain.splitlines() if line.strip()]
    remaining = [
        path
        for path in paths
        if path not in {"tests/api/docs.py", "graphify-out/cache/last_query_stamp"}
    ]
    if not any(path.startswith("docs/") or path.startswith("tests/") for path in remaining):
        assert "docs, and tests" not in ledger
        assert "docs, and tests" not in state
        # Bugs vs Fixes
        # Bug: After b5eb242 the docs said the tree was dirty for frame thinking, docs, tests, and the stamp, and the old assertion looked only for "docs, and tests".
        # Fix: When docs and tests are not dirty, those docs must not claim docs or tests are dirty.
        assert "docs, tests" not in ledger
        assert "docs, tests" not in state
        assert "frame thinking" not in ledger
        assert "frame thinking" not in state
    if not porcelain.strip():
        assert "working tree is dirty" not in ledger.lower()
        assert "working tree is dirty" not in state.lower()


def test_bench_meeting_initializes_mcp_with_the_current_protocol():
    bench = (ROOT / "scripts" / "bench_meeting.py").read_text()
    mcp = (ROOT / "MCP.md").read_text()
    # Bugs vs Fixes
    # Bug: The benchmark harness still initialized MCP with 2025-03-26, while the partner contract names 2025-11-25.
    # Fix: Require the harness to offer and fall back to the current protocol revision.
    assert "`protocolVersion` `2025-11-25`" in mcp
    assert '"protocolVersion": "2025-11-25"' in bench
    assert '"protocolVersion": "2025-03-26"' not in bench
    assert 'get("mcp-protocol-version", "2025-03-26")' not in bench
    assert 'get("mcp-protocol-version", "2025-11-25")' in bench


def test_mcp_get_meeting_says_the_fallback_ledger_stores_a_requested_purpose():
    mcp = (ROOT / "MCP.md").read_text()
    section = mcp.split("### `get_meeting`", 1)[1].split("### ", 1)[0]
    architecture = (ROOT / "docs" / "architecture" / "ARCHITECTURE.md").read_text()
    # Bugs vs Fixes
    # Bug: The partner contract can omit that the fallback ledger stores a requested purpose, so a reader cannot see why get_meeting names that purpose after a MemoryPort submit.
    # Fix: Require get_meeting and the architecture worker boundary to say the fallback ledger stores a requested purpose.
    assert "fallback ledger stores a requested purpose" in section
    assert "fallback ledger stores a requested purpose" in architecture


def test_mcp_get_meeting_says_the_fallback_ledger_stores_a_requested_model_override():
    mcp = (ROOT / "MCP.md").read_text()
    section = mcp.split("### `get_meeting`", 1)[1].split("### ", 1)[0]
    architecture = (ROOT / "docs" / "architecture" / "ARCHITECTURE.md").read_text()
    # Bugs vs Fixes
    # Bug: The partner contract can omit that get_meeting names recorded model overrides, so a reader cannot see why a requested slm or llm is readable after submit.
    # Fix: Require get_meeting and the architecture worker boundary to say the fallback ledger stores a requested model override.
    assert "`model_overrides`" in section
    assert "fallback ledger stores a requested model override" in section
    assert "fallback ledger stores a requested model override" in architecture


def test_mcp_read_graph_says_the_first_page_names_recorded_context():
    mcp = (ROOT / "MCP.md").read_text()
    section = mcp.split("### `read_graph`", 1)[1].split("### ", 1)[0]
    architecture = (ROOT / "docs" / "architecture" / "ARCHITECTURE.md").read_text()
    # Bugs vs Fixes
    # Bug: The partner contract can omit that read_graph names recorded context, so a reader cannot see why the graph reports the same purpose, names, and items as get_meeting.
    # Fix: Require the read_graph section and the architecture projection sentence to say the graph names recorded context.
    assert "Additive `context` on the first page" in section
    assert "read_graph` and the graph resource name recorded context" in architecture


def test_mcp_get_meeting_says_the_fallback_ledger_stores_requested_context_names():
    mcp = (ROOT / "MCP.md").read_text()
    section = mcp.split("### `get_meeting`", 1)[1].split("### ", 1)[0]
    architecture = (ROOT / "docs" / "architecture" / "ARCHITECTURE.md").read_text()
    # Bugs vs Fixes
    # Bug: The partner contract can omit that get_meeting names recorded context names, so a reader cannot see why requested proper nouns are readable after submit.
    # Fix: Require get_meeting and the architecture worker boundary to say the fallback ledger stores requested context names.
    assert "context.names" in mcp
    assert "fallback ledger stores requested context names" in section
    assert "fallback ledger stores requested context names" in architecture


def test_mcp_get_meeting_says_the_fallback_ledger_stores_a_requested_family():
    mcp = (ROOT / "MCP.md").read_text()
    section = mcp.split("### `get_meeting`", 1)[1].split("### ", 1)[0]
    architecture = (ROOT / "docs" / "architecture" / "ARCHITECTURE.md").read_text()
    # Bugs vs Fixes
    # Bug: The partner contract can omit that the fallback ledger stores a requested family, so a reader cannot see why get_meeting names Groq after a MemoryPort submit.
    # Fix: Require get_meeting and the architecture worker boundary to say the fallback ledger stores a requested family.
    assert "fallback ledger stores a requested family" in section
    assert "fallback ledger stores a requested analysis and speech family" in architecture


def test_mcp_submit_meeting_names_only_the_free_families():
    mcp = (ROOT / "MCP.md").read_text()
    section = mcp.split("### `submit_meeting`", 1)[1].split("### ", 1)[0]
    # Bugs vs Fixes
    # Bug: The partner contract omitted model_provider and speech_provider, so a reader could not see that Bedrock and Sonic are not accepted.
    # Fix: Require the submit_meeting section to name only the free families.
    assert "`model_provider`" in section
    assert "`nim`, `groq`, or `openrouter`" in section
    assert "`speech_provider`" in section
    assert "`fish` or `elevenlabs`" in section
    assert "bedrock" not in section.lower()
    assert "sonic" not in section.lower()


def test_model_routing_does_not_offer_bedrock_or_sonic_on_submit_meeting():
    routing = (ROOT / "docs" / "model-routing.md").read_text()
    # Bugs vs Fixes
    # Bug: Model routing still told partners that submit_meeting takes bedrock and sonic.
    # Fix: Require the MCP choice line to name only the free families.
    assert "`model_provider` (`nim` | `groq` | `openrouter`)" in routing
    assert "`speech_provider`" in routing and "(`fish` | `elevenlabs`)" in routing
    assert "`bedrock` | `nim`" not in routing
    assert "`sonic` | `fish`" not in routing


def test_ingest_comments_do_not_call_openrouter_super_vl_a_working_vision_model():
    ingest = (ROOT / "apps" / "worker" / "loop" / "ingest.py").read_text()
    # Bugs vs Fixes
    # Bug: The ingest comment still called OpenRouter Super VL a free vision model after the latest vision probe returned HTTP 503 on every OpenRouter key.
    # Fix: Require the comment to name that 503 result and the Particle frame fallback.
    assert "NIM Super VL and OpenRouter Super VL are the free vision models" not in ingest
    assert "OpenRouter Super VL vision is HTTP 503" in ingest
    assert "OpenRouter frames fall back to Particle" in ingest
