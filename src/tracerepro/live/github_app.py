"""The owner's GitHub App on this Mac (C3): which repositories it may use, and short-lived tokens.

The dashboard's "Connect GitHub" opens GitHub's own page for the App, where the owner picks the
repositories. Nothing GitHub sends back to the browser is trusted: the backend asks GitHub itself
(`sync_repos`). What it does, and the rules:

- **The App's private key stays here.** `GITHUB_APP_KEY_FILE` in `.env` names it; the file must
  be a regular file owned by this user and readable by nobody else (`chmod 600`), and must hold
  an RSA private key. The key signs a 9-minute token (a JWT) that only asks GitHub for the
  App's installations and for installation tokens.
- **Only the owner's own repositories.** An installation counts only if it is on the personal
  account `GITHUB_OWNER`; a repository only if that account owns it and it is not a fork or
  archived. Anything else is left out of `github_repos`.
- **One repository per token, one hour at most.** A fix job, a check or a draft PR gets an
  installation token for exactly that repository (`repository_ids`), with contents and pull
  request rights only; GitHub's answer is checked to say the same. Tokens are kept in memory,
  renewed 10 minutes before they expire, and never written to disk, the database or a log.
- **A project is checked before it is used** (`check_project`): the repository is still the
  owner's, the branch exists, and at its head the lock file passes the harness's lock rules and
  pins pytest, the server (uvicorn or gunicorn) and sentry-sdk, next to a pyproject.toml or
  setup.py. The project becomes "ready" or "error" with a message the dashboard shows.
"""

from __future__ import annotations

import base64
import logging
import os
import re
import stat
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

import jwt
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey
from cryptography.hazmat.primitives.serialization import load_pem_private_key

from tracerepro.dataset.lockfile import LockError, parse_lock
from tracerepro.live.env_file import ENV_FILE, read_env_file, require
from tracerepro.live.publisher import (
    API,
    GitHub,
    GitHubError,
    Opener,
    Publisher,
    PublishRefused,
    RepoTarget,
    check_owned,
)
from tracerepro.live.store import Project, Repo, Store

log = logging.getLogger(__name__)

APP_ID_KEY, KEY_FILE_KEY, OWNER_KEY = "GITHUB_APP_ID", "GITHUB_APP_KEY_FILE", "GITHUB_OWNER"
JWT_LIFE_S = 540  # GitHub accepts at most 10 minutes
RENEW_BEFORE_S = 600
MAX_KEY_BYTES = 16_384
MAX_FILE_BYTES = 1_000_000
MAX_REPOS = 500
REPO_PERMISSIONS = {"contents": "write", "pull_requests": "write", "metadata": "read"}
LIST_PERMISSIONS = {"metadata": "read"}
SERVERS = {"asgi": "uvicorn", "wsgi": "gunicorn"}
_APP_ID = re.compile(r"[0-9]{1,12}")
_OWNER = re.compile(r"[A-Za-z0-9-]{1,39}")
_REPO = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")
_SHA = re.compile(r"[0-9a-f]{40}")
# GitHub's installation tokens: `ghs_` then, since late 2026, up to several hundred characters
# that may include `.` and `-`. Nothing that could break out of an HTTP header (no spaces, line
# breaks, `:` or quotes).
_TOKEN = re.compile(r"ghs_[A-Za-z0-9_.-]{16,2000}")


class AppKeyError(RuntimeError):
    """The App's private key file is missing, unsafe or not an RSA key."""


class ProjectProblem(RuntimeError):
    """What the owner must change before a project can be used (shown on the dashboard)."""


def load_private_key(path: Path) -> str:
    """The PEM text of the App's key, refused unless only this user can read the file."""
    path = path.expanduser()
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise AppKeyError(f"{KEY_FILE_KEY}: no file at {path}") from None
    if not stat.S_ISREG(info.st_mode):
        raise AppKeyError(f"{KEY_FILE_KEY} must be a regular file, not a link or a folder")
    if info.st_uid != os.getuid():
        raise AppKeyError(f"{KEY_FILE_KEY} must belong to this user")
    if info.st_mode & 0o077:
        raise AppKeyError(f"{KEY_FILE_KEY} is readable by others: run chmod 600 {path}")
    if info.st_size > MAX_KEY_BYTES:
        raise AppKeyError(f"{KEY_FILE_KEY} is too large to be a private key")
    text = path.read_text(encoding="ascii", errors="replace")
    try:
        key = load_pem_private_key(text.encode(), password=None)
    except (ValueError, TypeError):
        raise AppKeyError(f"{KEY_FILE_KEY} is not a PEM private key") from None
    if not isinstance(key, RSAPrivateKey) or key.key_size < 2048:
        raise AppKeyError(f"{KEY_FILE_KEY} must be the App's RSA key (2048 bits or more)")
    return text


@dataclass(frozen=True)
class GitHubAppSettings:
    app_id: str
    owner: str
    private_key: str = field(repr=False)

    def __post_init__(self) -> None:
        if not _APP_ID.fullmatch(self.app_id):
            raise ValueError(f"{APP_ID_KEY} must be the App's number")
        if not _OWNER.fullmatch(self.owner):
            raise ValueError(f"{OWNER_KEY} must be a GitHub login")

    @classmethod
    def from_env_file(cls, path: Path = ENV_FILE) -> GitHubAppSettings:
        values = read_env_file({APP_ID_KEY, KEY_FILE_KEY, OWNER_KEY}, path)
        return cls(
            app_id=require(values, APP_ID_KEY),
            owner=require(values, OWNER_KEY),
            private_key=load_private_key(Path(require(values, KEY_FILE_KEY))),
        )


def _epoch(stamp: Any) -> float:
    if not isinstance(stamp, str):
        raise GitHubError("GitHub's token has no expiry")
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()


def _positive(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _within(granted: Any, asked: dict[str, str]) -> bool:
    """Whether GitHub granted no more than was asked (a read where a write was asked is less)."""
    if not isinstance(granted, dict):
        return False
    for name, level in granted.items():
        if name not in asked or level not in ("read", "write"):
            return False
        if level == "write" and asked[name] != "write":
            return False
    return True


class GitHubApp:
    """Talks to GitHub as the App; thread-safe (the pollers and the fix worker share it)."""

    def __init__(
        self,
        settings: GitHubAppSettings,
        *,
        opener: Opener | None = None,
        api: str = API,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self._opener = opener
        self._api = api
        self._clock = clock
        self._lock = threading.Lock()
        self._tokens: dict[tuple[int, int | None], tuple[str, float]] = {}

    def __repr__(self) -> str:
        return f"GitHubApp(app {self.settings.app_id}, owner {self.settings.owner})"

    @property
    def owner(self) -> str:
        return self.settings.owner

    def app_jwt(self) -> str:
        now = int(self._clock())
        claims = {"iat": now - 60, "exp": now + JWT_LIFE_S, "iss": self.settings.app_id}
        return jwt.encode(claims, self.settings.private_key, algorithm="RS256")

    def _github(self, token: str | Callable[[], str]) -> GitHub:
        return GitHub(token, opener=self._opener, api=self._api)

    # -- installation tokens ------------------------------------------------------------------

    def _new_token(self, installation_id: int, repo_id: int | None) -> tuple[str, float]:
        asked = REPO_PERMISSIONS if repo_id is not None else LIST_PERMISSIONS
        body: dict[str, Any] = {"permissions": asked}
        if repo_id is not None:
            body["repository_ids"] = [repo_id]
        reply = self._github(self.app_jwt).request(
            "POST", f"/app/installations/{installation_id}/access_tokens", body
        )
        token = reply.get("token") if isinstance(reply, dict) else None
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise GitHubError("GitHub's answer has no installation token")
        if not _within(reply.get("permissions"), asked):
            raise GitHubError("GitHub granted other rights than asked; the token is not used")
        if repo_id is not None:
            repos = reply.get("repositories")
            ids = [r.get("id") for r in repos] if isinstance(repos, list) else None
            if reply.get("repository_selection") != "selected" or ids != [repo_id]:
                raise GitHubError("GitHub's token is not limited to the one repository asked")
        return token, _epoch(reply.get("expires_at"))

    def token(self, installation_id: int, repo_id: int | None = None) -> str:
        """An installation token for one repository (or, without one, for listing only)."""
        if not _positive(installation_id):
            raise ValueError("bad installation id")
        if repo_id is not None and not _positive(repo_id):
            raise ValueError("bad repository id")
        key = (installation_id, repo_id)
        with self._lock:
            cached = self._tokens.get(key)
            if cached is not None and cached[1] - self._clock() > RENEW_BEFORE_S:
                return cached[0]
            fresh = self._new_token(installation_id, repo_id)
            self._tokens[key] = fresh
            return fresh[0]

    def client(self, installation_id: int, repo_id: int | None = None) -> GitHub:
        """A REST client whose token is renewed as needed."""
        return self._github(lambda: self.token(installation_id, repo_id))

    # -- repositories and projects ------------------------------------------------------------

    def repos(self) -> list[Repo]:
        """The repositories the App may use that the owner's personal account owns."""
        app = self._github(self.app_jwt)
        found: dict[int, Repo] = {}
        for page in range(1, 11):
            installations = app.request("GET", f"/app/installations?per_page=100&page={page}")
            if not isinstance(installations, list):
                raise GitHubError("GitHub's list of installations is not a list")
            for inst in installations:
                account = inst.get("account") or {}
                if (
                    str(account.get("login", "")).lower() != self.owner.lower()
                    or account.get("type") != "User"
                    or inst.get("suspended_at")
                ):
                    continue
                self._installation_repos(int(inst["id"]), found)
            if len(installations) < 100:
                break
        return sorted(found.values(), key=lambda r: r.full_name.lower())

    def _installation_repos(self, installation_id: int, found: dict[int, Repo]) -> None:
        gh = self.client(installation_id)
        for page in range(1, 11):
            reply = gh.request("GET", f"/installation/repositories?per_page=100&page={page}")
            repos = reply.get("repositories") if isinstance(reply, dict) else None
            if not isinstance(repos, list):
                raise GitHubError("GitHub's list of repositories is not a list")
            for r in repos:
                owner = r.get("owner") or {}
                name, repo_id = r.get("full_name"), r.get("id")
                if (
                    str(owner.get("login", "")).lower() != self.owner.lower()
                    or owner.get("type") != "User"
                    or r.get("fork") is not False
                    or r.get("archived") is not False
                    or not isinstance(name, str)
                    or not _REPO.fullmatch(name)
                    or not isinstance(repo_id, int)
                    or repo_id <= 0
                ):
                    continue
                if len(found) >= MAX_REPOS:
                    return
                found[repo_id] = Repo(
                    repo_id=repo_id, full_name=name, owner=str(owner["login"]),
                    private=bool(r.get("private", True)),
                    default_branch=str(r.get("default_branch") or "main")[:255],
                    installation_id=installation_id,
                )  # fmt: skip
            if len(repos) < 100:
                return

    def target(self, project: Project) -> RepoTarget:
        return RepoTarget(project.repo_id, project.full_name, project.branch, self.owner)

    def repo_client(self, project: Project) -> GitHub:
        return self.client(project.installation_id, project.repo_id)

    def publisher(self, project: Project) -> Publisher:
        return Publisher(self.target(project), self.repo_client(project))


def _file(gh: GitHub, repo: str, path: str, sha: str) -> bytes | None:
    """A file at a commit, or None when there is none."""
    try:
        found = gh.request("GET", f"/repos/{repo}/contents/{quote(path)}?ref={sha}")
    except GitHubError as exc:
        if exc.status == 404:
            return None
        raise
    if not isinstance(found, dict) or found.get("type") != "file":
        return None
    if int(found.get("size", 0)) > MAX_FILE_BYTES or found.get("encoding") != "base64":
        raise ProjectProblem(f"{path} is too large to read")
    return base64.b64decode(str(found.get("content", "")))


def check_project(app: GitHubApp, project: Project) -> str:
    """The checks a project must pass before anything is built from it; a short summary, or
    `ProjectProblem` with what to change."""
    gh = app.repo_client(project)
    try:
        record = gh.request("GET", f"/repositories/{project.repo_id}")
    except GitHubError as exc:
        if exc.status in (403, 404):
            raise ProjectProblem(
                f"the GitHub App cannot see {project.full_name}: add it to the App's "
                "repositories on GitHub, then sync again"
            ) from None
        raise
    try:
        name = check_owned(record, app.target(project))
    except PublishRefused as exc:
        raise ProjectProblem(str(exc)) from None
    try:
        branch = gh.request("GET", f"/repos/{name}/branches/{quote(project.branch, safe='')}")
    except GitHubError as exc:
        if exc.status == 404:
            raise ProjectProblem(f"{name} has no branch {project.branch!r}") from None
        raise
    sha = str((branch.get("commit") or {}).get("sha", ""))
    if not _SHA.fullmatch(sha):
        raise ProjectProblem(f"GitHub gave no commit for {project.branch!r}")
    raw = _file(gh, name, project.lock_file, sha)
    if raw is None:
        raise ProjectProblem(f"there is no {project.lock_file} on {project.branch}")
    try:
        pins = parse_lock(raw.decode())
    except (LockError, UnicodeDecodeError) as exc:
        why = str(exc)[:200]
        raise ProjectProblem(f"{project.lock_file} breaks the lock rules: {why}") from None
    server = SERVERS.get(project.server_kind)
    if server is None:
        raise ProjectProblem("the server kind must be ASGI or WSGI")
    missing = sorted({"pytest", "sentry-sdk", server} - {p.key for p in pins})
    if missing:
        raise ProjectProblem(f"{project.lock_file} must pin {', '.join(missing)}")
    if _file(gh, name, "pyproject.toml", sha) is None and _file(gh, name, "setup.py", sha) is None:
        raise ProjectProblem("the repository needs a pyproject.toml or setup.py at its root")
    return f"{name}@{project.branch} ({sha[:12]}): {len(pins)} pinned packages, {server} found"


class ProjectChecker:
    """Checks every project in "checking" (new or edited) and marks it ready or error."""

    def __init__(self, store: Store, app: GitHubApp, interval: float = 5.0) -> None:
        self.store = store
        self.app = app
        self.interval = interval

    def check_once(self) -> int:
        done = 0
        for project in self.store.projects(status="checking"):
            try:
                message = check_project(self.app, project)
                status = "ready"
            except ProjectProblem as exc:
                status, message = "error", str(exc)
            except GitHubError as exc:
                if exc.status is None or exc.status >= 500:  # GitHub or the network: try later
                    log.warning("project %s: %s", project.id, str(exc)[:200])
                    continue
                status, message = "error", f"GitHub refused a check: {str(exc)[:300]}"
            self.store.set_project_status(project.id, status, message[:1000],
                                          if_updated_at=project.updated_at)  # fmt: skip
            done += 1
        return done

    def run(self, stop: threading.Event) -> None:
        while True:
            try:
                self.check_once()
            except Exception as exc:  # the store or GitHub is down: keep going
                log.warning("project check failed: %s", type(exc).__name__)
            if stop.wait(self.interval):
                return


def sync_repos(app: GitHubApp, store: Store) -> str:
    """The `sync_repos` command: refresh `github_repos` from GitHub's own answer."""
    repos = app.repos()
    store.replace_repos(repos)
    if not repos:
        return (f"no repositories: install the App on {app.owner}'s repositories "
                "(only your own, not forks or archived ones)")  # fmt: skip
    return f"{len(repos)} repositor{'y' if len(repos) == 1 else 'ies'} synced"
