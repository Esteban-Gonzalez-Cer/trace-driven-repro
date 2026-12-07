"""The live demo's draft-PR publisher (spec §10, development plan §8.3; C3 for projects).

It opens one **draft** pull request on the repository of the project that crashed, with the
patch, the model's crash check as a regression test, and the model's short explanation of the
cause. It talks to GitHub's REST API with the standard library.

Rules, each checked before anything is written:

- **The owner's own repository only.** The target is a linked project's repository, looked up by
  GitHub's number for it (so a rename cannot redirect it): its name must still be the one synced
  from GitHub, it must belong to the owner's personal account (`GITHUB_OWNER`), and it must not
  be a fork or archived. The token is the GitHub App's installation token for that one
  repository (`github_app.py`), so it cannot write anywhere else either. The pull request goes
  from a new `tracerepro/{job}` branch to the project's branch of that same repository.
- **The code the patch was made for.** A crash event names the commit the running app was built
  from (`release`). It must be a full 40-hex SHA, exist in the repository and be in the base
  branch's history (GitHub's compare API says `ahead` or `identical`), so a commit pushed to
  someone's fork of the public repository, which GitHub also serves by SHA, is never built on.
  The new commit's parent is that release; the files the patch touches are read from it, the
  harness's diff rules (no workflow, dependency or test-config changes) pass again, and the patch
  is applied on the host.
- **Only clean patches.** A run whose submitted patch did not run clean is not published.
- **Nothing the model or the app wrote is read as markup or as a command.** The explanation and
  the replayed response go into fenced text blocks; `@` mentions and `#123` references are broken
  so no one is notified and no issue is linked. The title and commit message are ours.
- **The token stays here.** It lives in memory only, is sent only to `api.github.com`
  (redirects are refused, so it cannot follow one elsewhere), and is removed from every error
  message.
"""

from __future__ import annotations

import base64
import contextlib
import json
import re
import tempfile
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from tracerepro.agent.pipeline import AgentResult
from tracerepro.dataset.manifest import Manifest
from tracerepro.sandbox.runner import Workspace
from tracerepro.sandbox.validator import ApplyStatus, apply_patch, validate

API = "https://api.github.com"
API_HOST = "api.github.com"
CHECK_PATH = "tests/test_tracerepro_regression.py"
BRANCH_PREFIX = "tracerepro/"
EXPLANATION_LIMIT = 1_000
REPLAY_LIMIT = 500
TIMEOUT_S = 30
_REPO = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")
_BRANCH = re.compile(r"[A-Za-z0-9._/-]{1,100}")
_SHA = re.compile(r"[0-9a-f]{40}")
_JOB = re.compile(r"[0-9a-f]{12}")
_OWNER = re.compile(r"[A-Za-z0-9-]{1,39}")
_ZWSP = "​"  # zero-width space: breaks a mention or a reference without hiding the text
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
# Invisible or direction-changing characters: they could hide or reorder text a reviewer reads.
_INVISIBLE = re.compile("[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")

Opener = Callable[..., Any]
Token = str | Callable[[], str]


class PublishRefused(RuntimeError):
    """A rule above was not met; nothing was written to GitHub."""


class GitHubError(RuntimeError):
    """GitHub answered with an error (the token never appears in the message)."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # a redirect becomes an HTTPError instead of a second request


def default_opener() -> Opener:
    return urllib.request.build_opener(_NoRedirect()).open


@dataclass(frozen=True)
class RepoTarget:
    """Where a project's draft PRs go: GitHub's number for the repository, the name it had when
    synced, the branch the PR targets, and the owner's login (`GITHUB_OWNER`)."""

    repo_id: int
    full_name: str
    base: str
    owner: str

    def __post_init__(self) -> None:
        if not isinstance(self.repo_id, int) or isinstance(self.repo_id, bool) or self.repo_id <= 0:
            raise ValueError("the repository number must be a positive integer")
        if not _REPO.fullmatch(self.full_name) or ".." in self.full_name:
            raise ValueError(f"the repository must be owner/name, not {self.full_name[:60]!r}")
        if not _BRANCH.fullmatch(self.base) or ".." in self.base:
            raise ValueError("the base is not a branch name")
        if not _OWNER.fullmatch(self.owner):
            raise ValueError("the owner is not a GitHub login")


class GitHub:
    """A small REST client: JSON in and out, one host, no redirects, the token kept out of
    every message."""

    def __init__(self, token: Token, *, opener: Opener | None = None, api: str = API) -> None:
        if urlsplit(api).hostname not in (API_HOST, "127.0.0.1", "localhost"):
            raise ValueError("GitHub calls go to api.github.com only")
        self._token = token  # a string, or a function giving the current one (short-lived tokens)
        self._last = token if isinstance(token, str) else ""
        self._open = opener or default_opener()
        self._api = api.rstrip("/")

    def __repr__(self) -> str:
        return "GitHub(<token hidden>)"

    def _current(self) -> str:
        self._last = self._token() if callable(self._token) else self._token
        return self._last

    def scrub(self, text: str) -> str:
        return text.replace(self._last, "<token>") if self._last else text

    def request(self, method: str, path: str, body: Mapping[str, Any] | None = None) -> Any:
        segments = path.split("?", 1)[0].split("/")[1:]
        if (
            not path.startswith("/")
            or "//" in path
            or "\\" in path
            or any(seg in (".", "..") for seg in segments)
        ):
            raise ValueError(f"bad API path {path[:80]!r}")
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self._api + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self._current()}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "trace-driven-repro-demo")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with self._open(req, timeout=TIMEOUT_S) as reply:
                raw = reply.read(5_000_000)
        except urllib.error.HTTPError as exc:
            detail = ""
            with contextlib.suppress(ValueError, AttributeError):
                detail = str(json.loads(exc.read(20_000) or b"{}").get("message", ""))
            raise GitHubError(
                self.scrub(f"{method} {path}: HTTP {exc.code} {detail}"[:300]), exc.code
            ) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GitHubError(self.scrub(f"{method} {path}: {exc}"[:300])) from None
        return json.loads(raw) if raw else None


# --- what goes into the pull request -----------------------------------------------------------


def defuse(text: str) -> str:
    """Model or payload text, made inert for GitHub: no control characters, no mentions, no
    issue or commit references (`#12`, `owner/repo#12`, `GH-12`)."""
    text = _INVISIBLE.sub("", _CONTROL.sub("", text))
    text = re.sub(r"@(?=[A-Za-z0-9_-])", "@" + _ZWSP, text)
    text = re.sub(r"#(?=\d)", "#" + _ZWSP, text)
    return re.sub(r"(?i)\bgh-(?=\d)", "GH-" + _ZWSP, text)


def inline(text: str) -> str:
    """Text for one inline code span: no backtick or line break can end it early."""
    return re.sub(r"[`\r\n]+", " ", text).strip()[:300] or "?"


def fenced(text: str) -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{text}\n{fence}"


def explanation_of(result: AgentResult) -> str:
    """The model's 2-3 sentence explanation: its final reply's prose before the first edit."""
    if not result.final_from:
        return ""
    reply = result.attempts[result.final_from - 1].reply
    head = re.split(r"(?m)^FILE:", reply, maxsplit=1)[0].strip()
    if len(head) > EXPLANATION_LIMIT:
        head = head[:EXPLANATION_LIMIT].rstrip() + " …"
    return defuse(head)


def crash_of(payload: Mapping[str, Any]) -> tuple[str, str]:
    """(exception type, innermost in-app frame as file:line in function) from a checked payload."""
    value = payload["exception"]["values"][-1]
    frames = [f for f in value["stacktrace"]["frames"] if f.get("in_app")]
    top = frames[-1] if frames else value["stacktrace"]["frames"][-1]
    where = f"{top['filename']}:{top['lineno']} in {top['function']}"
    return inline(defuse(value["type"])), inline(defuse(where))


def publishable(result: AgentResult) -> str | None:
    """Why this run is not published, or None if it is."""
    if result.final_diff is None or not result.final_from:
        return "no patch was submitted"
    final = result.attempts[result.final_from - 1]
    if final.outcome != "clean":
        return f"the submitted patch did not run clean ({final.outcome})"
    return None


@dataclass(frozen=True)
class Replay:
    """The crashing request replayed against a preview of the fixed app: the status code it got
    and the start of the response body (the app's text, made inert in the PR body)."""

    status: int
    body: str = ""

    def __post_init__(self) -> None:
        if type(self.status) is not int or not 100 <= self.status <= 599:
            raise ValueError("a replay status is an HTTP status code")

    def line(self) -> str:
        try:
            phrase = HTTPStatus(self.status).phrase
        except ValueError:
            phrase = ""
        return f"{self.status} {phrase}".strip()

    def text(self) -> str:
        body = self.body
        if len(body) > REPLAY_LIMIT:
            body = body[:REPLAY_LIMIT].rstrip() + " …"
        return defuse(body)


def pr_body(
    job: str,
    manifest: Manifest,
    result: AgentResult,
    payload: Mapping[str, Any],
    release: str,
    replay: Replay | None = None,
) -> str:
    kind, where = crash_of(payload)
    final = result.attempts[(result.final_from or 1) - 1]
    check = {
        ("valid", "passes"): "reproduced the crash on the buggy code and passes with the patch",
        ("valid", "still_fails"): "reproduced the crash, and still fails with the patch",
    }.get((final.check or "", final.check_after or ""), "did not reproduce the crash on the "
          "buggy code, so it does not confirm this patch")  # fmt: skip
    explanation = explanation_of(result) or "(the model gave no explanation)"
    lines = [
        "> [!WARNING]",
        "> **AI-generated draft for human review.** Written by an AI model from a crash report "
        "alone. Do not merge without reading and testing it.",
        "",
        f"**Crash:** `{kind}` at `{where}`",
        "",
        "**The model's explanation of the cause** (its own words, not checked):",
        "",
        fenced(explanation),
        "",
        "**What was checked before this PR was opened**",
        "",
        "- The patch passes the harness's diff rules (source files only; at most 3 files and "
        "40 lines; no tests, configuration, packaging or workflow files).",
        "- The app's existing tests that passed before still pass with it, in an offline sandbox.",
        f"- The crash check (`{CHECK_PATH}`) {check}.",
    ]
    if replay is not None:
        lines += [
            "- Replayed the request that crashed against a preview of the fixed app: "
            f"{replay.line()}",
            "",
            f"**The preview's response** (the app's own text, first {REPLAY_LIMIT} characters):",
            "",
            fenced(replay.text() or "(empty)"),
        ]
    lines += [
        "",
        "Not checked: whether this is the fix the maintainers would make. No maintainers' test "
        "was run.",
        "",
        "<sub>",
        f"trace-driven-repro live demo · job `{job}` · bug `{manifest.id}` · release "
        f"`{release[:12]}` · Pipeline B2 as measured · {result.tokens_used:,} tokens · "
        f"attempt {result.final_from}",
        "</sub>",
    ]
    return "\n".join(lines) + "\n"


# --- publishing -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Target:
    repo: str
    base: str  # the branch the pull request goes to
    base_sha: str  # where that branch points now
    release: str | None = None  # the commit the patch is built on, in the base's history


def check_owned(repo: Mapping[str, Any], target: RepoTarget) -> str:
    """GitHub's record of a repository (`GET /repositories/{id}`) against the owner rule; the
    repository's name, or `PublishRefused`."""
    name = str(repo.get("full_name", ""))
    owner = repo.get("owner") or {}
    if repo.get("id") != target.repo_id or name.lower() != target.full_name.lower():
        raise PublishRefused(
            f"{target.full_name} is now {name[:140] or 'gone'} (renamed or moved): sync again"
        )
    if str(owner.get("login", "")).lower() != target.owner.lower() or owner.get("type") != "User":
        raise PublishRefused(f"{name} does not belong to {target.owner}'s own account")
    if repo.get("fork") is not False:
        raise PublishRefused(f"{name} is a fork: draft PRs go to the owner's own repositories")
    if repo.get("archived") is not False:
        raise PublishRefused(f"{name} is archived")
    return name


class Publisher:
    def __init__(self, target: RepoTarget, github: GitHub) -> None:
        self.target = target
        self.gh = github

    def check_target(self, release_sha: str | None = None) -> Target:
        """The rules on where the PR goes and what it is built on; `PublishRefused` if one fails.
        Without a release only the repository rules are checked."""
        if release_sha is not None and (
            not isinstance(release_sha, str) or not _SHA.fullmatch(release_sha)
        ):
            raise PublishRefused("the crash's release is not a full commit SHA (40 hex digits)")
        name = check_owned(self.gh.request("GET", f"/repositories/{self.target.repo_id}"),
                           self.target)  # fmt: skip
        ref = self.gh.request("GET", f"/repos/{name}/git/ref/heads/{quote(self.target.base)}")
        base_sha = ref["object"]["sha"]
        if release_sha is None:
            return Target(name, self.target.base, base_sha)
        self._in_history(name, release_sha)
        return Target(name, self.target.base, base_sha, release_sha)

    def _in_history(self, repo: str, sha: str) -> None:
        """Refuse unless `sha` is a commit in the base branch's history."""
        base = quote(self.target.base)
        try:
            found = self.gh.request("GET", f"/repos/{repo}/git/commits/{sha}")
            compared = self.gh.request("GET", f"/repos/{repo}/compare/{sha}...{base}?per_page=1")
        except GitHubError as exc:
            if exc.status in (404, 422):
                raise PublishRefused(
                    f"the release {sha[:12]} is not a commit of {repo}:{self.target.base}"
                ) from None
            raise
        status = compared.get("status")
        same = (found.get("sha"), compared.get("merge_base_commit", {}).get("sha"))
        if status not in ("ahead", "identical") or same != (sha, sha):
            raise PublishRefused(
                f"the release {sha[:12]} is not in {repo}:{self.target.base}'s history "
                f"({str(status)[:20]})"
            )

    def _file(self, target: Target, path: str) -> bytes:
        found = self.gh.request(
            "GET", f"/repos/{target.repo}/contents/{quote(path)}?ref={target.release}"
        )
        if not isinstance(found, dict) or found.get("type") != "file":
            raise PublishRefused(f"{path} is not a file at the release commit")
        return base64.b64decode(found["content"])

    def patched_files(self, target: Target, diff: str, check: str | None) -> dict[str, bytes]:
        """New contents of every file the patch touches, made on the host from the release
        commit's files, plus the crash check."""
        if target.release is None:
            raise PublishRefused("no release commit to build on")
        validation = validate(diff)
        if not validation.ok:
            raise PublishRefused("the patch breaks the diff rules: " + "; ".join(
                f"{v.rule} {v.path}" for v in validation.violations))  # fmt: skip
        files: dict[str, bytes] = {}
        with tempfile.TemporaryDirectory() as tmp:
            ws = Workspace(Path(tmp))
            for f in validation.files:
                if f.old_path is None or f.new_path is None or f.old_path != f.new_path:
                    raise PublishRefused(f"{f.path}: only edits of existing files are published")
                dest = ws.repo / f.path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(self._file(target, f.path))
            applied = apply_patch(ws, diff)
            if applied.status is not ApplyStatus.APPLIED:
                raise PublishRefused(f"the patch does not apply to the release: {applied.message}")
            for f in validation.files:
                files[f.path] = (ws.repo / f.path).read_bytes()
        if check:
            files[CHECK_PATH] = check.encode()
        return files

    def publish(
        self,
        job: str,
        manifest: Manifest,
        result: AgentResult,
        payload: Mapping[str, Any],
        replay: Replay | None = None,
    ) -> str:
        """Open the draft PR, built on the crash's `release` commit, and return its URL."""
        reason = publishable(result)
        if reason is not None:
            raise PublishRefused(reason)
        assert result.final_diff is not None
        if not isinstance(job, str) or not _JOB.fullmatch(job):
            raise PublishRefused("bad job id")
        if replay is not None and not isinstance(replay, Replay):
            raise PublishRefused("bad replay")
        release = payload.get("release")
        if not isinstance(release, str) or not _SHA.fullmatch(release):
            raise PublishRefused("the crash's release is not a full commit SHA (40 hex digits)")
        target = self.check_target(release)
        files = self.patched_files(target, result.final_diff, result.check)
        kind, where = crash_of(payload)
        r = f"/repos/{target.repo}"
        base_tree = self.gh.request("GET", f"{r}/git/commits/{release}")["tree"]["sha"]
        tree = [
            {"path": path, "mode": "100644", "type": "blob", "sha": self.gh.request(
                "POST", f"{r}/git/blobs",
                {"content": base64.b64encode(data).decode(), "encoding": "base64"})["sha"]}
            for path, data in files.items()
        ]  # fmt: skip
        new_tree = self.gh.request("POST", f"{r}/git/trees", {"base_tree": base_tree, "tree": tree})
        message = (
            f"Fix {kind} at {where} (AI-generated draft)\n\n"
            f"trace-driven-repro live demo, job {job}, built on release {release[:12]}. "
            "For human review; not merged.\n"
        )
        commit = self.gh.request(
            "POST", f"{r}/git/commits",
            {"message": message, "tree": new_tree["sha"], "parents": [release]},
        )  # fmt: skip
        branch = f"{BRANCH_PREFIX}{job}"
        self.gh.request(
            "POST", f"{r}/git/refs", {"ref": f"refs/heads/{branch}", "sha": commit["sha"]}
        )
        pr = self.gh.request("POST", f"{r}/pulls", {
            "title": f"[AI draft] Fix {kind} in {manifest.id}",
            "head": branch,
            "base": target.base,
            "body": pr_body(job, manifest, result, payload, release, replay),
            "draft": True,
            "maintainer_can_modify": False,
        })  # fmt: skip
        base = pr.get("base") or {}
        if (
            pr.get("draft") is not True
            or str((base.get("repo") or {}).get("full_name", "")).lower() != target.repo.lower()
            or base.get("ref") != target.base
        ):
            raise GitHubError(
                f"the pull request {pr.get('html_url')} is not a draft on {target.repo}:"
                f"{target.base}"
            )
        return str(pr["html_url"])
