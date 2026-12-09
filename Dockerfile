# The twin in one image. SPDX-License-Identifier: Apache-2.0
#
# Deliberately boring: a slim base, the package plus its runtime dependencies, no compiler
# left behind, and the migrations and web assets copied in because the application reads both
# from disk at runtime rather than from a build step.
#
#     docker build -t tawam .
#     docker run --rm -p 8000:8000 -e TAWAM_DATABASE_URL=... tawam
#
# or, with the database, `docker compose up --build`.
FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# psql is not needed at runtime; pg8000 is the driver and is pure Python, so there is no
# build toolchain to install and nothing to strip afterwards.
WORKDIR /app

# The wheel declares runtime data files, so every referenced path must exist before build.
# Keeping this in one layer also makes the image build match a normal source installation.
COPY pyproject.toml README.md LICENSE NOTICE /app/
COPY src /app/src
COPY web /app/web
COPY migrations /app/migrations
COPY catalog.yaml /app/catalog.yaml
RUN pip install --no-cache-dir ".[postgres]"

# Run as a non-root user that owns nothing but its own working directory.
RUN useradd --create-home --uid 10001 tawam && chown -R tawam:tawam /app
USER tawam

ENV TAWAM_HOST=0.0.0.0 \
    TAWAM_TRUSTED_PROXY_IPS= \
    TAWAM_PORT=8000

EXPOSE 8000

# The twin's own readiness signal, not a TCP probe: /health names the catalogue hash and the
# clock, which is what "ready" means for this application.
HEALTHCHECK --interval=15s --timeout=10s --start-period=40s --retries=5 \
    CMD python -c "import urllib.request,sys; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=5).status == 200 else 1)"

CMD ["python", "-m", "tawam.api.serve"]
