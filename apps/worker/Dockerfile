# Motivation vs Logic
# Motivation: The worker Lambda, the retained Fargate analysis task, and the
# chart sandbox share one image. Staging analysis runs on the worker Lambda
# or a one-off Fargate task. The sandbox task is started only by RunTask.
# Logic: Same runtime as the API image. The default command is idle.py, which
# stays up without reading SQS. Build with --platform linux/arm64 from the
# repo root (`docker build -f apps/worker/Dockerfile .`).

FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates curl unzip \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL "https://awscli.amazonaws.com/awscli-exe-linux-aarch64.zip" -o /tmp/awscliv2.zip \
    && unzip -q /tmp/awscliv2.zip -d /tmp \
    && /tmp/aws/install \
    && rm -rf /tmp/aws /tmp/awscliv2.zip

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY apps/api apps/api
COPY apps/worker apps/worker
COPY apps/worker/lambda_runner.py /app/lambda_runner.py
COPY contracts contracts
COPY cache/transcripts/ /tmp/quotient/
COPY cache/artifacts/ /tmp/quotient/artifacts/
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
    PYTHONPATH="/app/apps/worker:/app/apps/api" \
    QUOTIENT_TRANSCRIPT_CACHE_DIR=/tmp/quotient
CMD ["python", "apps/worker/idle.py"]
