"""Selection logic: fetch a repository at two commits and ask wake which tests the change can reach.

The analysis of a commit (parsing, call graph, reachability bitsets) is the expensive part, so it is
cached per (repository, head commit). Repeated requests for the same head reuse it.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

from wake.analyze import ALL, Project
from wake.cli import changed_defs, changed_lines
from wake.select import Selector

SHA = re.compile(r"^[0-9a-f]{7,40}$")
PKG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_./-]{0,200}$")


class RequestError(Exception):
    """Invalid input. `status` is the HTTP status the server returns."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


@dataclass
class Analysis:
    workdir: str
    project: Project
    items: list[str]
    selector: Selector
    seconds: float


def collect_items(pkg_dir: str, timeout: float = 300.0) -> list[str]:
    """pytest node ids relative to the package's parent directory (the naming wake's analysis uses).

    Collection imports the repository's test modules, so the environment needs whatever those
    imports need. If nothing is collected, fail loudly instead of reporting "0 tests selected".
    """
    parent = os.path.dirname(os.path.abspath(pkg_dir))
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider",
                            f"--rootdir={parent}", os.path.basename(os.path.abspath(pkg_dir))],
                           capture_output=True, text=True, cwd=parent, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise RequestError("test collection timed out", 504) from e
    items = sorted(line for line in r.stdout.splitlines() if "::" in line)
    if not items:
        tail = (r.stdout + r.stderr).strip().splitlines()[-3:]
        raise RequestError("pytest collected no tests; the server's environment may be missing the "
                           "repository's dependencies: " + " | ".join(t.strip()[:200] for t in tail), 422)
    return items


def _git(args: list[str], cwd: str, timeout: float) -> str:
    try:
        r = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    except subprocess.TimeoutExpired as e:
        raise RequestError("git timed out", 504) from e
    if r.returncode != 0:
        raise RequestError(f"git {args[0]} failed: {r.stderr.strip()[:300]}", 422)
    return r.stdout


class Service:
    def __init__(self, allowed_repos: set[str], cache_size: int = 4, git_timeout: float = 120.0):
        self.allowed = allowed_repos
        self.git_timeout = git_timeout
        self._cache: OrderedDict[tuple[str, str], Analysis] = OrderedDict()
        self._cache_size = cache_size
        self._lock = threading.Lock()
        self._root = tempfile.mkdtemp(prefix="wake-service-")

    # ---------------- validation ----------------

    def validate(self, body: dict) -> tuple[str, str, str, str]:
        if not isinstance(body, dict):
            raise RequestError("body must be a JSON object")
        repo, base, head, pkg = (body.get(k) for k in ("repo", "base", "head", "package"))
        for name, value in (("repo", repo), ("base", base), ("head", head), ("package", pkg)):
            if not isinstance(value, str) or not value:
                raise RequestError(f"'{name}' is required and must be a string")
        if repo not in self.allowed:
            raise RequestError("repository is not on this server's allowlist", 403)
        for name, value in (("base", base), ("head", head)):
            if not SHA.match(value):
                raise RequestError(f"'{name}' must be a commit SHA (7-40 lowercase hex characters)")
        if not PKG.match(pkg) or ".." in pkg.split("/"):
            raise RequestError("'package' must be a relative path inside the repository")
        return repo, base, head, pkg

    # ---------------- analysis ----------------

    def _checkout(self, repo: str, head: str, base: str) -> str:
        work = tempfile.mkdtemp(dir=self._root)
        _git(["init", "-q"], work, self.git_timeout)
        _git(["fetch", "-q", "--no-tags", "--depth", "1", repo, head, base], work, self.git_timeout)
        _git(["checkout", "-q", "--detach", head], work, self.git_timeout)
        return work

    def _analysis(self, repo: str, head: str, base: str, pkg: str) -> tuple[Analysis, bool]:
        key = (repo, head, pkg)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key], True
        t0 = time.perf_counter()
        work = self._checkout(repo, head, base)
        pkg_dir = os.path.join(work, pkg)
        if not os.path.isdir(pkg_dir):
            shutil.rmtree(work, ignore_errors=True)
            raise RequestError(f"package directory '{pkg}' not found at {head[:12]}", 422)
        project = Project(pkg_dir)
        items = collect_items(pkg_dir)
        analysis = Analysis(work, project, items, Selector(project, items, fallback=ALL), time.perf_counter() - t0)
        with self._lock:
            self._cache[key] = analysis
            while len(self._cache) > self._cache_size:
                _, old = self._cache.popitem(last=False)
                shutil.rmtree(old.workdir, ignore_errors=True)
        return analysis, False

    def select(self, body: dict) -> dict:
        repo, base, head, pkg = self.validate(body)
        t0 = time.perf_counter()
        a, cached = self._analysis(repo, head, base, pkg)
        # The base commit may not be in a cached checkout's history yet; fetch it if needed.
        _git(["fetch", "-q", "--no-tags", "--depth", "1", repo, base], a.workdir, self.git_timeout)
        diff = _git(["diff", "-U0", base, head, "--", pkg], a.workdir, self.git_timeout)
        # Diff paths are relative to the repository root; make them absolute so no chdir is needed.
        changes = {os.path.join(a.workdir, p): lines for p, lines in changed_lines(diff).items()}
        targets, modules = changed_defs(a.project, changes)

        if modules:
            chosen, reason = list(a.items), f"module-level change in {', '.join(sorted(modules))}"
        else:
            bits = 0
            for q in targets:
                bits |= a.selector.items_reaching(q)
            for k, it in enumerate(a.items):
                if a.project.test_entry(it) is None:  # no static entry point: can't rule it out
                    bits |= 1 << k
            chosen, reason = [a.items[k] for k in range(len(a.items)) if (bits >> k) & 1], None
        return {
            "repo": repo, "base": base, "head": head, "package": pkg,
            "changed_definitions": sorted(targets),
            "module_level_changes": sorted(modules),
            "selected": chosen,
            "selected_count": len(chosen),
            "total_tests": len(a.items),
            "select_all_reason": reason,
            "analysis_cached": cached,
            "analysis_seconds": round(a.seconds, 3),
            "request_seconds": round(time.perf_counter() - t0, 3),
        }
