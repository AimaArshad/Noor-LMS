# PostgreSQL 16 (same Alpine base as before) + the pgvector extension.
# pgvector stores the "meaning" vectors used by the notes search (RAG).
# Keeping the Alpine base means the existing database volume keeps working.
FROM postgres:16-alpine

ARG PGVECTOR_VERSION=v0.8.7

# OPTFLAGS="" = portable build (no -march=native); with_llvm=no = no JIT bitcode needed.

RUN apk add --no-cache --virtual .build-deps git build-base \
    && git clone --branch "${PGVECTOR_VERSION}" --depth 1 https://github.com/pgvector/pgvector.git /tmp/pgvector \
    && cd /tmp/pgvector \
    && make OPTFLAGS="" with_llvm=no \
    && make install with_llvm=no \
    && cd / \
    && rm -rf /tmp/pgvector \
    && apk del .build-deps
