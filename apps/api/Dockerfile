# Motivation vs Logic
# Motivation: The API Lambda serves MCP. Local analysis still runs inside the
# API process. Staging analysis runs on the worker Lambda or a one-off Fargate
# task. The image has to contain ffmpeg, the AWS CLI, the worker tree, and
# contracts, laid out the way the process resolves them on disk.
# Logic: Bookworm slim. Build with --platform linux/arm64 from the repo root
# (`docker build -f apps/api/Dockerfile .`). The process listens on 0.0.0.0
# because CloudFront and the Lambda adapter are not on the loopback interface.

FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl unzip \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-aarch64.zip" -o /tmp/awscliv2.zip \
    && unzip -q /tmp/awscliv2.zip -d /tmp \
    && /tmp/aws/install \
    && rm -rf /tmp/aws /tmp/awscliv2.zip

WORKDIR /app
COPY --from=public.ecr.aws/awsguru/aws-lambda-adapter:0.9.1 /lambda-adapter /opt/extensions/lambda-adapter
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY apps/api apps/api
COPY apps/worker apps/worker
COPY contracts contracts
COPY cache/transcripts/ /tmp/quotient/
COPY cache/artifacts/ /tmp/quotient/artifacts/
RUN python -m compileall -q /app
# Bugs vs Fixes
# Bug: contracts/registry.json is mode 600. Lambda runs the image as its own
# user and ignores USER, so opening that file raised PermissionError and
# analysis stopped before transcription.
# Fix: After the chown, grant every uid read access and directory traversal.
RUN useradd --create-home --uid 10001 quotient \
    && chown -R quotient:quotient /app /tmp/quotient \
    && chmod -R a+rX /app /tmp/quotient
USER quotient
ENV PYTHONUNBUFFERED=1 \
    PYTHONOPTIMIZE=1 \
    QUOTIENT_TRANSCRIPT_CACHE_DIR=/tmp/quotient
EXPOSE 8080
CMD ["python", "-m", "uvicorn", "quotient.app:create_app", "--factory", "--app-dir", "apps/api", "--host", "0.0.0.0", "--port", "8080"]
