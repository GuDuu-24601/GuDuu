# GuDuu Identity 鏡像。構建上下文為倉庫根目錄：
#   docker build -f distro/identity/Dockerfile -t guduu-identity .
# 外部依賴只從帶哈希的鎖文件安裝；本倉自有包以 --no-deps 安裝。
FROM python:3.12-slim@sha256:78387bc3881b8273120a12ebe6c1ab22b018ccc2c9adf565ae1ac9b536e184ea

ARG GUDUU_SOURCE_VERSION=development
ARG GUDUU_SOURCE_REVISION=unknown
LABEL org.opencontainers.image.title="GuDuu Identity" \
      org.opencontainers.image.version="${GUDUU_SOURCE_VERSION}" \
      org.opencontainers.image.revision="${GUDUU_SOURCE_REVISION}"

RUN groupadd --gid 65532 guduu \
    && useradd --uid 65532 --gid 65532 --no-create-home \
        --home-dir /nonexistent --shell /usr/sbin/nologin guduu

COPY node/identity/requirements.lock.txt /tmp/requirements.lock.txt
RUN pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock.txt \
    && rm /tmp/requirements.lock.txt

COPY packages/editions /src/packages/editions
COPY packages/identity /src/packages/identity
COPY editions/global /src/editions/global
COPY node/identity /src/node/identity
COPY node/org /src/node/org
COPY contracts /src/contracts
RUN pip install --no-cache-dir --no-deps --no-build-isolation \
        /src/packages/editions /src/packages/identity /src/editions/global /src/node/identity /src/node/org /src/contracts \
    && pip uninstall -y setuptools \
    && rm -rf /src

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONHASHSEED=random

USER 65532:65532
EXPOSE 8090
CMD ["gunicorn", "--bind", "0.0.0.0:8090", "--workers", "2", "--access-logfile", "-", \
     "guduu_node_identity.serve:app_from_env()"]
