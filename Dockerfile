# hq-growth: Python 3.12 service + Node (only for the AI CLIs). Every version is pinned.
# Base image pinned by tag AND digest (python:3.12.16-slim-bookworm, linux/amd64 + arm64 index digest).
FROM python:3.12.16-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64

# Node 22 LTS (Node 20 is end-of-life since 2026-04-30; both CLIs need node >= 20). See docs/BUILD_NOTES.md.
ARG NODE_VERSION=22.23.5
ARG NODE_SHA256_X64=cdeb8670a0c81f51b4dc4ac61919f9b1ad917b304bf8221eb939570663d240f8
ARG NODE_SHA256_ARM64=2babb9eb5264860d540849f4b064a6fbdebcdc323657d9d382ce23d313fd5e09
ARG CODEX_VERSION=0.173.0
ARG GEMINI_VERSION=0.72.0
ARG TARGETARCH

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=America/Los_Angeles \
    HQ_DATA_DIR=/data \
    HQ_CONFIG_DIR=/app/config \
    HQ_FIXTURES_DIR=/app/tests/fixtures \
    CODEX_HOME=/data/codex \
    GEMINI_CLI_HOME=/data/gemini \
    TMPDIR=/data/tmp \
    NO_UPDATE_NOTIFIER=1

# No apt: python:slim already ships ca-certificates and tzdata; Node comes from the pinned, checksummed tarball.
COPY docker/install_node.py /tmp/install_node.py
RUN set -eux; \
    case "${TARGETARCH:-amd64}" in \
      amd64) arch=x64; sha="$NODE_SHA256_X64" ;; \
      arm64) arch=arm64; sha="$NODE_SHA256_ARM64" ;; \
      *) echo "unsupported arch ${TARGETARCH}"; exit 1 ;; \
    esac; \
    python /tmp/install_node.py "$NODE_VERSION" "$arch" "$sha"; \
    rm /tmp/install_node.py; \
    node --version; npm --version

RUN npm install -g --no-audit --no-fund "@openai/codex@${CODEX_VERSION}" "@google/gemini-cli@${GEMINI_VERSION}" \
 && npm cache clean --force \
 && codex --version && gemini --version

WORKDIR /app
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir --no-deps . && rm -rf build
COPY config ./config
COPY migrations ./migrations
COPY tests/fixtures ./tests/fixtures

RUN useradd --create-home --uid 10001 app \
 && mkdir -p /data/codex /data/gemini /data/tmp \
 && chown -R app:app /data
USER app
VOLUME ["/data"]

HEALTHCHECK --interval=5m --timeout=30s --start-period=2m --retries=3 \
  CMD ["python", "-m", "hqgrowth", "selfcheck", "--quick"]
CMD ["python", "-m", "hqgrowth", "scheduler"]
