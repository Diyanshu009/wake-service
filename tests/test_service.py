"""End-to-end tests: a real git repository on disk, a real server on a free port, real HTTP requests."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import urllib.error
import urllib.request

import pytest

from wake_service.core import Service
from wake_service.server import build_server

FIXTURE = os.path.join(os.path.dirname(__file__), "fixture_demo")


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}).stdout.strip()


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    """Three commits: the fixture package, a change inside kou(), and a module-level change."""
    root = tmp_path_factory.mktemp("repo")
    shutil.copytree(FIXTURE, root / "demo")
    git(root, "init", "-q", "-b", "main")
    git(root, "add", ".")
    git(root, "commit", "-qm", "base")
    base = git(root, "rev-parse", "HEAD")

    core = root / "demo" / "core.py"
    core.write_text(core.read_text().replace("def kou(x):\n    return x", "def kou(x):\n    return x + 0"))
    git(root, "commit", "-qam", "change kou")
    func_change = git(root, "rev-parse", "HEAD")

    core.write_text(core.read_text() + "\nCONSTANT = 1\n")
    git(root, "commit", "-qam", "module-level change")
    module_change = git(root, "rev-parse", "HEAD")
    return {"url": f"file://{root}", "base": base, "func": func_change, "module": module_change}


@pytest.fixture(scope="module")
def server(repo):
    srv = build_server(Service({repo["url"]}), host="127.0.0.1", port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def call(url, body=None, content_type="application/json"):
    data = None if body is None else (body if isinstance(body, bytes) else json.dumps(body).encode())
    req = urllib.request.Request(url, data=data, headers={"Content-Type": content_type})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_health(server):
    for path in ("/health", "/healthz"):
        assert call(server + path) == (200, {"status": "ok", "version": "0.1.0"})


def test_function_change_selects_only_reaching_tests(server, repo):
    status, out = call(server + "/v1/select", {"repo": repo["url"], "base": repo["base"],
                                               "head": repo["func"], "package": "demo"})
    assert status == 200, out
    assert out["changed_definitions"] == ["demo.core.kou"]
    # kou is only reachable through the ALGORITHMS dispatch dict in steiner().
    assert out["selected"] == ["demo/tests/test_demo.py::test_steiner[kou]",
                               "demo/tests/test_demo.py::test_steiner[mehlhorn]"]
    assert out["selected_count"] < out["total_tests"]
    assert out["select_all_reason"] is None


def test_second_request_reuses_cached_analysis(server, repo):
    body = {"repo": repo["url"], "base": repo["base"], "head": repo["func"], "package": "demo"}
    call(server + "/v1/select", body)
    status, out = call(server + "/v1/select", body)
    assert status == 200 and out["analysis_cached"] is True


def test_module_level_change_selects_everything(server, repo):
    status, out = call(server + "/v1/select", {"repo": repo["url"], "base": repo["func"],
                                               "head": repo["module"], "package": "demo"})
    assert status == 200, out
    assert out["module_level_changes"] == ["demo.core"]
    assert out["selected_count"] == out["total_tests"]


@pytest.mark.parametrize("patch,status", [
    ({"repo": "https://github.com/someone/else"}, 403),
    ({"head": "main"}, 400),
    ({"package": "../etc"}, 400),
    ({"package": None}, 400),
    ({"package": "nope"}, 422),
])
def test_rejects_bad_input(server, repo, patch, status):
    body = {"repo": repo["url"], "base": repo["base"], "head": repo["func"], "package": "demo", **patch}
    code, out = call(server + "/v1/select", body)
    assert code == status and "error" in out


def test_rejects_wrong_content_type_and_unknown_paths(server):
    assert call(server + "/v1/select", b"{}", "text/plain")[0] == 415
    assert call(server + "/v1/other", {})[0] == 404
    assert call(server + "/nope")[0] == 404


def test_rejects_large_and_malformed_bodies(server):
    assert call(server + "/v1/select", b"x" * 20000)[0] == 413
    assert call(server + "/v1/select", b"{not json")[0] == 400


def test_reports_when_no_tests_can_be_collected(tmp_path):
    """A package whose tests can't be collected must produce an error, not an empty selection."""
    root = tmp_path / "r"
    (root / "pkg" / "tests").mkdir(parents=True)
    (root / "pkg" / "__init__.py").write_text("")
    (root / "pkg" / "tests" / "__init__.py").write_text("")
    (root / "pkg" / "tests" / "test_x.py").write_text("import not_installed_anywhere\n\ndef test_x():\n    pass\n")
    git(root, "init", "-q", "-b", "main"); git(root, "add", "."); git(root, "commit", "-qm", "a")
    base = git(root, "rev-parse", "HEAD")
    (root / "pkg" / "__init__.py").write_text("X = 1\n"); git(root, "commit", "-qam", "b")
    head = git(root, "rev-parse", "HEAD")
    url = f"file://{root}"
    srv = build_server(Service({url}), host="127.0.0.1", port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        code, out = call(f"http://127.0.0.1:{srv.server_address[1]}/v1/select",
                         {"repo": url, "base": base, "head": head, "package": "pkg"})
    finally:
        srv.shutdown()
    assert code == 422 and "collected no tests" in out["error"]
