# syntax=docker/dockerfile:1
FROM python:3.12-slim AS build
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY pyproject.toml README.md ./
COPY wake_service ./wake_service
# Test collection imports the analyzed repository's tests, so the image carries their dependencies.
# networkx's conftest also checks that networkx is installed. Override for other allowlisted repos.
ARG TARGET_PACKAGES="networkx"
RUN pip install --no-cache-dir --prefix=/install . ${TARGET_PACKAGES}

FROM python:3.12-slim
# git is needed at runtime to fetch the repositories being analyzed.
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 app
COPY --from=build /install /usr/local
USER app
ENV PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz', timeout=2)"
CMD ["wake-service"]
