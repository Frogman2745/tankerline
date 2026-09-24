# Tankerline — NOT FOR OPERATIONAL USE.
#
# Two-stage build. The wheel is built once and installed into a slim runtime that carries
# no compiler and no build tooling.
#
# The SOP corpus (CISRM and PMS 505 PDFs, ~5.5 MB) is fetched at build time only when
# FETCH_SOP=true. Without it the service starts normally and the /api/sop/search endpoint
# reports 503 with instructions — a missing corpus degrades one endpoint rather than
# preventing the service from running.

# ---------------------------------------------------------------- build
FROM python:3.12-slim AS build

WORKDIR /build
RUN pip install --no-cache-dir build

COPY pyproject.toml ./
COPY src ./src
RUN python -m build --wheel --outdir /dist

# ---------------------------------------------------------------- runtime
FROM python:3.12-slim AS runtime

# Never run as root. The service needs no privilege: it reads config and computes.
RUN useradd --create-home --uid 10001 tankerline

WORKDIR /app

COPY --from=build /dist/*.whl /tmp/
# Install the wheel with its declared [api] extra rather than naming fastapi and uvicorn
# again here. Two lists of version constraints drift; pyproject.toml is the single source.
RUN pip install --no-cache-dir "$(ls /tmp/*.whl)[api]" && rm -rf /tmp/*.whl

# Configuration and reference data are read at runtime and are part of the deployment,
# not the package: changing a parameter should not require rebuilding the wheel.
COPY config ./config
COPY data ./data
COPY scripts ./scripts

ARG FETCH_SOP=false
RUN if [ "$FETCH_SOP" = "true" ]; then \
        python scripts/fetch_sop_documents.py --dir /app/data/sop ; \
    fi

RUN chown -R tankerline:tankerline /app
USER tankerline

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TANKERLINE_NOT_FOR_OPERATIONAL_USE=1

EXPOSE 8010

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8010/api/health', timeout=4).status==200 else 1)"

CMD ["uvicorn", "tankerline.api.app:app", "--host", "0.0.0.0", "--port", "8010"]
