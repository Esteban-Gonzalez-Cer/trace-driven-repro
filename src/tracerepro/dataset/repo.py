"""Upstream repository access: a bare clone cache and `.git`-free snapshots of one commit.

A private repository is read with a short-lived token given to git through its environment
(`github_auth_env`): never in the address, on the command line or in the clone's config, and
removed from git's error messages.
"""

from __future__ import annotations

import base64
import os
import re
import subprocess
import tempfile
from pathlib import Path


class RepoError(RuntimeError):
    """A git operation failed or a commit is missing."""


GIT_TIMEOUT_S = 600  # a clone or fetch that stalls must not block the fix worker for good


def _base_env() -> dict[str, str]:
    """Git's environment: no prompts, and none of this Mac's saved git settings (no credential
    helper, LFS filter or hook from ~/.gitconfig or the system config runs here)."""
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }


def github_auth_env(token: str) -> dict[str, str]:
    """Git settings, as environment variables, that send `token` to github.com only and never
    follow a redirect (so it cannot be carried to another host)."""
    if not token or any(c.isspace() for c in token):
        raise ValueError("bad token")
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "2",
        "GIT_CONFIG_KEY_0": "http.https://github.com/.extraHeader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
        "GIT_CONFIG_KEY_1": "http.followRedirects",
        "GIT_CONFIG_VALUE_1": "false",
    }


def _scrub(text: str, env: dict[str, str] | None) -> str:
    for key, value in (env or {}).items():
        if key.startswith("GIT_CONFIG_VALUE_") and len(value) > 8:
            text = text.replace(value, "<hidden>").replace(value.rsplit(" ", 1)[-1], "<hidden>")
    return text


def _git(args: list[str], *, env: dict[str, str] | None = None) -> str:
    try:
        result = subprocess.run(
            ["git", *args],
            env={**_base_env(), **(env or {})},
            capture_output=True,
            text=True,
            check=False,
            timeout=GIT_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        what = args[0] if args else ""
        raise RepoError(f"git {what} took longer than {GIT_TIMEOUT_S} s") from None
    if result.returncode != 0:
        raise RepoError(_scrub(f"git {' '.join(args)} failed: {result.stderr.strip()}", env))
    return result.stdout


def has_commit(git_dir: Path, sha: str) -> bool:
    try:
        _git(["--git-dir", str(git_dir), "cat-file", "-e", f"{sha}^{{commit}}"])
    except RepoError:
        return False
    return True


def ensure_clone(
    location: str, cache_dir: Path, name: str, commits: list[str],
    *, env: dict[str, str] | None = None,
) -> Path:  # fmt: skip
    """Return a bare clone of `location` under `cache_dir` that contains every commit in `commits`.

    `location` may be a URL, a local repository, or a git bundle file; `env` carries a token for a
    private repository (`github_auth_env`).
    """
    git_dir = cache_dir / f"{name}.git"
    if not git_dir.exists():
        cache_dir.mkdir(parents=True, exist_ok=True)
        _git(["clone", "--bare", "--quiet", location, str(git_dir)], env=env)
    missing = [c for c in commits if not has_commit(git_dir, c)]
    if missing:
        _git(["--git-dir", str(git_dir), "fetch", "--quiet", location, *missing], env=env)
    still_missing = [c for c in commits if not has_commit(git_dir, c)]
    if still_missing:
        raise RepoError(f"commits not found in {location}: {still_missing}")
    return git_dir


def fetch_branch(
    git_dir: Path, location: str, branch: str, *, env: dict[str, str] | None = None
) -> str:
    """Fetch `branch` of `location` into `refs/tracerepro/{branch}` and return that ref."""
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,100}", branch) or ".." in branch:
        raise RepoError(f"bad branch name {branch[:40]!r}")
    ref = f"refs/tracerepro/{branch}"
    _git(["--git-dir", str(git_dir), "fetch", "--quiet", location, f"+refs/heads/{branch}:{ref}"],
         env=env)  # fmt: skip
    return ref


def is_ancestor(git_dir: Path, sha: str, ref: str) -> bool:
    """Whether commit `sha` is in the history of `ref` (or is `ref` itself)."""
    try:
        _git(["--git-dir", str(git_dir), "merge-base", "--is-ancestor", sha, ref])
    except RepoError:
        return False
    return True


def materialize(git_dir: Path, sha: str, dest: Path) -> None:
    """Write the tree of commit `sha` into `dest`, with no `.git`.

    Uses a throwaway index plus `checkout-index` rather than `git archive`, so files marked
    `export-ignore` in `.gitattributes` (often the test suite) are still included.
    """
    if dest.exists() and any(dest.iterdir()):
        raise RepoError(f"destination is not empty: {dest}")
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        common = ["--git-dir", str(git_dir), "--work-tree", str(dest)]
        _git([*common, "read-tree", sha], env=env)
        _git(
            ["-c", "core.autocrlf=false", *common, "checkout-index", "--all", "--force"],
            env=env,
        )


def first_parent(git_dir: Path, sha: str) -> str:
    """The first parent of `sha`: the buggy commit for both squash and merge-commit fixes."""
    return _git(["--git-dir", str(git_dir), "rev-parse", f"{sha}^1"]).strip()


def changed_files(git_dir: Path, a: str, b: str) -> dict[str, tuple[str, int, int]]:
    """Path -> (status letter, lines added, lines removed) between two commits, without renames.

    Binary files report -1 for both counts.
    """
    base = ["--git-dir", str(git_dir), "diff", "--no-renames", "--no-ext-diff"]
    statuses = {}
    for line in _git([*base, "--name-status", a, b]).splitlines():
        status, _, path = line.partition("\t")
        statuses[path] = status[:1]
    result = {}
    for line in _git([*base, "--numstat", a, b]).splitlines():
        added, removed, path = line.split("\t", 2)
        counts = (-1, -1) if added == "-" else (int(added), int(removed))
        result[path] = (statuses.get(path, "M"), *counts)
    return result


def show_file(git_dir: Path, sha: str, path: str) -> bytes:
    try:
        result = subprocess.run(
            ["git", "--git-dir", str(git_dir), "show", f"{sha}:{path}"],
            env=_base_env(),
            capture_output=True,
            check=False,
            timeout=GIT_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        raise RepoError(f"git show took longer than {GIT_TIMEOUT_S} s") from None
    if result.returncode != 0:
        raise RepoError(f"git show {sha}:{path} failed: {result.stderr.decode(errors='replace')}")
    return result.stdout


def diff(git_dir: Path, a: str, b: str, paths: list[str], *, context: int = 3) -> str:
    """Unified diff of `paths` between two commits, in the format `git apply -p1` expects."""
    return _git(
        ["--git-dir", str(git_dir), "diff", "--no-renames", "--no-ext-diff", "--no-color",
         "--full-index", f"-U{context}", a, b, "--", *paths]
    )  # fmt: skip


_VERSION_RE = re.compile(r"^v?([0-9]+(?:\.[0-9]+){0,3})$")


def tag_version(git_dir: Path, sha: str) -> str | None:
    """The version of the newest release tag reachable from `sha` (for example `26.1.0` from
    tag `26.1.0` or `v26.1.0`), or None. Deterministic for a fixed commit: tags made later
    cannot be reachable from it."""
    try:
        tags = _git(["--git-dir", str(git_dir), "tag", "--merged", sha])
    except RepoError:
        return None
    versions = [m.group(1) for t in tags.split() if (m := _VERSION_RE.match(t))]
    if not versions:
        return None
    return max(versions, key=lambda v: tuple(int(x) for x in v.split(".")))


def clone_name(repo: str) -> str:
    """Cache directory name for a manifest/candidate `repo` value."""
    return repo.replace("/", "__").replace(":", "_")
