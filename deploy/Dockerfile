# syntax=docker/dockerfile:1
FROM --platform=$BUILDPLATFORM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS frontend
WORKDIR /src
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
ARG TARGETARCH
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    HF_HOME=/srv/models HF_HUB_CACHE=/srv/models/hub OMP_NUM_THREADS=2 \
    MKL_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 TOKENIZERS_PARALLELISM=false
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tesseract-ocr tesseract-ocr-eng libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY deploy/requirements-*.txt /tmp/
RUN --mount=type=cache,target=/root/.cache/pip \
    case "$TARGETARCH" in arm64) arch=aarch64 ;; amd64) arch=x86_64 ;; *) exit 1 ;; esac \
    && pip install --no-compile --only-binary=:all: pip==26.3.1 \
    && pip install --no-compile --only-binary=:all: -r "/tmp/requirements-$arch.txt" \
    && pip check
COPY findagain/ findagain/
COPY demo/ demo/
COPY --from=frontend /src/dist frontend/dist/
COPY deploy/start.sh /usr/local/bin/findagain-demo
RUN groupadd --gid 10001 findagain && useradd --uid 10001 --gid findagain --no-create-home findagain \
    && install -o findagain -g findagain -d /srv/catalog /srv/models \
    && chmod 755 /usr/local/bin/findagain-demo
USER findagain
ENTRYPOINT ["/usr/local/bin/findagain-demo"]
