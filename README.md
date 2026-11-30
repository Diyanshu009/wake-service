# wake-service: Test Selection API for Python Repositories

[![ci](https://github.com/Diyanshu009/wake-service/actions/workflows/ci.yml/badge.svg)](https://github.com/Diyanshu009/wake-service/actions/workflows/ci.yml)

An HTTP API around [wake](https://github.com/Diyanshu009/wake), my static test selector for Python. Send it a repository and two commits; it returns the pytest tests that the change can reach. Packaged as a container and deployed on Google Cloud Run: `https://wake-service-312603229389.us-central1.run.app` (try `/health`).

```console
$ curl -s -X POST localhost:8080/v1/select -H 'Content-Type: application/json' -d '{
    "repo": "https://github.com/networkx/networkx",
    "base": "3739ec9b18de3cf217ccb7510fefec76b79578ef",
    "head": "8452f83512c72302ed21ed21fcb3fac35972ef34",
    "package": "networkx"}'
{"changed_definitions": ["networkx.algorithms.components.strongly_connected.kosaraju_strongly_connected_components", ...],
 "selected_count": 4, "total_tests": 10275, "analysis_cached": false, "analysis_seconds": 18.372, ...}
```

That request is networkx's fix to `kosaraju_strongly_connected_components` (PR #9021): 4 of 10,275 tests can reach the changed code.

## Architecture

```mermaid
flowchart LR
    client["client / CI job"] -->|"POST /v1/select"| http["server.py<br/>ThreadingHTTPServer<br/>validation, JSON errors"]
    http --> svc["core.py Service"]
    svc -->|"cache miss"| git["git fetch --depth 1<br/>base + head"]
    git --> wake["wake: parse, call graph,<br/>pytest collection, reachability bitsets"]
    wake --> cache[("LRU cache<br/>keyed by repo, head, package")]
    svc -->|"cache hit"| cache
    svc --> diff["git diff base..head"]
    diff --> pick["changed definitions -> selected tests"]
```

- **Server** (`wake_service/server.py`): standard library `http.server`, one thread per request, no web framework. Request bodies are capped at 16 KiB, non-JSON content types are rejected, unexpected errors return a generic 500 without a traceback, and every request is logged as one JSON line.
- **Service** (`wake_service/core.py`): validates input, fetches only the two commits (`--depth 1`), builds wake's analysis for the head commit and caches it. The diff between base and head is mapped to changed definitions, and wake's reachability bitsets give the tests. If code at module level changed, every test is selected, as in wake's CLI.
- **Cache:** the analysis is the expensive step, so it is kept in an LRU cache keyed by (repository, head commit, package). Each entry owns its checkout directory, which is deleted on eviction.

## API

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/health` | none | `{"status": "ok", "version": "0.1.0"}` (`/healthz` also works locally; Cloud Run reserves paths ending in `z`) |
| POST | `/v1/select` | `repo`, `base`, `head`, `package` | selected tests, changed definitions, timing, cache hit or miss |

`base` and `head` must be commit SHAs, `package` a relative path to the package directory inside the repository, and `repo` one of the URLs in `ALLOWED_REPOS`.

| Status | Meaning |
|---|---|
| 400 | missing field, malformed JSON, bad SHA or package path |
| 403 | repository not on the allowlist |
| 413 | body over 16 KiB |
| 415 | Content-Type is not `application/json` |
| 422 | git could not fetch the commits, the package directory does not exist, or pytest collected no tests |
| 504 | git timed out |

## Measurements

Same request (networkx's kosaraju fix, PR #9021), not a benchmark:

| where | tests selected | first request (fetch + analysis) | repeat (cached) |
|---|---:|---:|---:|
| local, 2 vCPU, Python 3.13, networkx's optional deps installed | 4 of 10,275 | 19.3 s | 0.8 s |
| Cloud Run, 2 vCPU / 2 GiB, Python 3.12, no optional deps | 4 of 9,248 | 39.0 s | 1.4 s |

The Cloud Run image collects fewer tests because tests that need numpy or scipy are skipped when those aren't installed. Peak memory for one networkx analysis was about 285 MB locally. A second commit (#8993) also edited module-level code in a test file, so the service selected every test rather than guessing.

## Security model

Collecting tests runs pytest on the fetched repository, which executes that repository's code. The service therefore only analyzes repositories listed in `ALLOWED_REPOS`, runs as a non-root user in the container, and accepts commit SHAs rather than branch names, so a request can't point it at a moving ref. It has no authentication of its own. On Cloud Run, either keep the allowlist to public repositories you trust or remove `--allow-unauthenticated` and call it with an identity token.

## Run it

Locally (Python 3.12+, git):

```bash
pip install -e .
ALLOWED_REPOS=https://github.com/networkx/networkx wake-service   # listens on :8080
```

With Docker:

```bash
docker build -t wake-service .
docker run -p 8080:8080 -e ALLOWED_REPOS=https://github.com/networkx/networkx wake-service
```

On Google Cloud Run (needs a project with billing enabled and `gcloud auth login`):

```bash
PROJECT=your-project-id ./deploy/cloudrun.sh
```

## Tests

```bash
python -m pytest -q
```

The tests build a real git repository with three commits (a base, a change inside one function, and a module-level change), start the server on a free port and send real HTTP requests. They cover selection through a dispatch table, the cache, the select-all rule and each error status. CI runs them on Python 3.12 and 3.13, then builds the Docker image and checks `/health` on the running container.

## Limitations

- Collecting tests imports the repository's test modules, so the image must contain their dependencies. The default image installs networkx (its conftest requires it); set the `TARGET_PACKAGES` build argument for other repositories. If nothing is collected, the API returns 422 with pytest's last lines instead of an empty selection.

- Analyses are cached in memory, so they are lost when an instance restarts, and each Cloud Run instance has its own cache.
- A cold request on a large repository takes about 20 seconds, done inside the request. A queue with background workers would suit heavier use.
- Selection quality is wake's: on networkx, every affected test was selected for 91.6% of functions, so the full suite should still run before merging. See wake's README for the evaluation.

## Layout

```
wake_service/server.py   HTTP routing, validation of transport, structured logs
wake_service/core.py     input validation, git fetch, analysis cache, selection
tests/test_service.py    end-to-end tests against a temporary git repository
Dockerfile               multi-stage build, non-root runtime user, healthcheck
deploy/cloudrun.sh       Cloud Run deployment with gcloud
```
