"""The live demo's draft-PR publisher against a fake GitHub: no network, no token. Covers the
rules in `publisher.py`: the project's repository only, looked up by GitHub's number (owned by
the owner's personal account, not a fork, not renamed or archived), the crash's release commit
as the parent and only when it is in the branch's history, clean patches only, the diff rules
re-checked, an always-draft PR, model and app text made inert, and a token that never leaves the
request header (no redirects, scrubbed from errors, hidden in reprs)."""

import base64
import http.server
import io
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from tracerepro.live.publisher import (
    CHECK_PATH,
    GitHub,
    GitHubError,
    Publisher,
    PublishRefused,
    Replay,
    RepoTarget,
    crash_of,
    defuse,
    fenced,
    inline,
)

from ..agent.test_pipeline import CLEAN, FIXTURE, GOLD, REGRESSED, TOY, payload, run

TOKEN = "github_pat_" + "x" * 40
REPO = "owner/tiny_lib"
REPO_ID = 4242
JOB = "0123456789ab"
RELEASE = "a" * 40  # the commit the crashing app was built from, behind main
MAIN = "b" * 40  # where main points now
CHECK = "def test_crash():\n    assert True\n"


class Reply(io.BytesIO):
    def __enter__(self) -> "Reply":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakeGitHub:
    """Answers the calls the publisher makes; records every request. `errors` maps a path
    prefix to the HTTP status GitHub answers it with."""

    def __init__(self, **repo: Any) -> None:
        self.repo = {
            "id": REPO_ID, "full_name": REPO, "owner": {"login": "owner", "type": "User"},
            "fork": False, "archived": False, **repo,
        }  # fmt: skip
        self.compare: dict[str, Any] = {"status": "ahead", "merge_base_commit": {"sha": RELEASE}}
        self.errors: dict[str, int] = {}
        self.pr: dict[str, Any] = {}
        self.calls: list[tuple[str, str, Any]] = []
        self.headers: list[dict[str, str]] = []

    def __call__(self, req: urllib.request.Request, timeout: float = 0) -> Reply:
        method, url = req.get_method(), req.full_url
        path = url.removeprefix("https://api.github.com")
        body = json.loads(req.data) if req.data else None  # type: ignore[arg-type]
        self.calls.append((method, path, body))
        self.headers.append(dict(req.header_items()))
        for prefix, code in self.errors.items():
            if path.startswith(prefix):
                raise urllib.error.HTTPError(
                    url,
                    code,
                    "error",
                    {},
                    io.BytesIO(b'{"message": "Not Found"}'),  # type: ignore[arg-type]
                )
        return Reply(json.dumps(self.answer(method, path, body)).encode())

    def answer(self, method: str, path: str, body: Any) -> Any:
        r = f"/repos/{REPO}"
        if path == f"/repositories/{REPO_ID}":
            return self.repo
        if path == f"{r}/git/ref/heads/main":
            return {"object": {"sha": MAIN}}
        if path == f"{r}/compare/{RELEASE}...main?per_page=1":
            return self.compare
        if path.startswith(f"{r}/contents/"):
            file, query = path.removeprefix(f"{r}/contents/").split("?")
            assert query == f"ref={RELEASE}"  # files are read at the release, not at main
            data = (FIXTURE / "buggy" / file).read_bytes()
            return {"type": "file", "content": base64.b64encode(data).decode()}
        if path == f"{r}/git/commits/{RELEASE}":
            return {"sha": RELEASE, "tree": {"sha": "t0"}}
        if method == "POST":
            kind = path.rsplit("/", 1)[-1]
            if kind == "pulls":
                self.pr = body
                return {"draft": body["draft"], "html_url": "https://github.com/owner/tiny_lib/pull/1",
                        "base": {"ref": body["base"], "repo": {"full_name": REPO}}}  # fmt: skip
            return {"sha": f"{kind}-sha"}
        raise AssertionError(f"unexpected call {method} {path}")

    @property
    def writes(self) -> list[tuple[str, str, Any]]:
        return [c for c in self.calls if c[0] != "GET"]


def crash(release: Any = RELEASE) -> dict[str, Any]:
    return {**payload(), "release": release}


def publisher(fake: FakeGitHub) -> Publisher:
    return Publisher(RepoTarget(REPO_ID, REPO, "main", "owner"), GitHub(TOKEN, opener=fake))


def result(tmp_path: Path, reply: str = GOLD, runs: Any = (CLEAN,)) -> Any:
    res, _, _ = run(tmp_path, [reply] * 2, list(runs) * 2)
    res.check = CHECK
    return res


def test_a_clean_patch_becomes_a_draft_pr_on_the_demo_repo(tmp_path: Path) -> None:
    fake = FakeGitHub()
    url = publisher(fake).publish(JOB, TOY, result(tmp_path), crash())
    assert url == "https://github.com/owner/tiny_lib/pull/1"
    assert {path.split("/")[2] for _, path, _ in fake.calls if path.startswith("/repos/")} == {
        "owner"
    } and all(f"/repos/{REPO}" in p for _, p, _ in fake.calls if p.startswith("/repos/"))
    (tree,) = [b for m, p, b in fake.writes if p.endswith("/git/trees")]
    assert tree["base_tree"] == "t0" and {t["path"] for t in tree["tree"]} == {
        "tiny_lib/report.py",
        CHECK_PATH,
    }
    blobs = [base64.b64decode(b["content"]).decode() for m, p, b in fake.writes if "blobs" in p]
    assert any("default=0" in text for text in blobs) and CHECK in blobs
    (commit,) = [b for m, p, b in fake.writes if p.endswith("/git/commits")]
    assert commit["parents"] == [RELEASE] and "AI-generated draft" in commit["message"]
    (ref,) = [b for m, p, b in fake.writes if p.endswith("/git/refs")]
    assert ref["ref"] == f"refs/heads/tracerepro/{JOB}"
    pr = fake.pr
    assert pr["draft"] is True and pr["maintainer_can_modify"] is False
    assert (pr["head"], pr["base"]) == (f"tracerepro/{JOB}", "main")
    assert "AI-generated draft for human review" in pr["body"]
    assert "The app's existing tests" in pr["body"] and "library" not in pr["body"]
    assert "Replayed" not in pr["body"]  # no replay given, none claimed
    assert "The cause is max() on an empty sequence." in pr["body"]
    assert "FILE:" not in pr["body"]  # the edits are in the commit, not the text
    assert all(h["Authorization"] == f"Bearer {TOKEN}" for h in fake.headers)


@pytest.mark.parametrize(
    ("repo", "why"),
    [
        ({"fork": True}, "is a fork"),
        ({"fork": None}, "is a fork"),
        ({"owner": {"login": "pallets", "type": "User"}}, "does not belong"),
        ({"owner": {"login": "owner", "type": "Organization"}}, "does not belong"),
        ({"owner": {"login": "owner"}}, "does not belong"),
        ({"full_name": "owner/other_lib"}, "renamed or moved"),
        ({"id": 1}, "renamed or moved"),
        ({"archived": True}, "archived"),
    ],
)
def test_anything_but_the_owners_own_repo_is_refused_before_any_write(
    tmp_path: Path, repo: dict[str, Any], why: str
) -> None:
    fake = FakeGitHub(**repo)
    with pytest.raises(PublishRefused, match=why):
        publisher(fake).publish(JOB, TOY, result(tmp_path), crash())
    with pytest.raises(PublishRefused, match=why):
        publisher(fake).check_target()  # the repository rules alone
    assert fake.writes == []


def test_the_repo_is_looked_up_by_number_not_by_name() -> None:
    fake = FakeGitHub()
    publisher(fake).check_target()
    assert fake.calls[0][1] == f"/repositories/{REPO_ID}"
    assert not any(p in ("/user", f"/repos/{REPO}") for _, p, _ in fake.calls)


def test_a_redirect_from_github_is_an_error_not_followed() -> None:
    fake = FakeGitHub()
    fake.errors[f"/repositories/{REPO_ID}"] = 301
    with pytest.raises(GitHubError, match="HTTP 301"):
        publisher(fake).check_target()
    assert fake.writes == []


@pytest.mark.parametrize(
    "release",
    [None, "", "a" * 39, "a" * 41, "A" * 40, "g" * 40, "main", f"{'a' * 40}/../x", 12345],
)
def test_the_release_must_be_a_full_sha(tmp_path: Path, release: Any) -> None:
    fake = FakeGitHub()
    with pytest.raises(PublishRefused, match="40 hex digits"):
        publisher(fake).publish(JOB, TOY, result(tmp_path), crash(release))
    with pytest.raises(PublishRefused, match="40 hex digits"):
        publisher(fake).check_target(release if release is not None else "x")
    assert fake.calls == []  # refused before any call


def test_the_release_is_required(tmp_path: Path) -> None:
    fake = FakeGitHub()
    with pytest.raises(PublishRefused, match="40 hex digits"):
        publisher(fake).publish(JOB, TOY, result(tmp_path), payload())
    assert fake.calls == []


@pytest.mark.parametrize(
    "compare",
    [
        {"status": "diverged", "merge_base_commit": {"sha": "c" * 40}},
        {"status": "behind", "merge_base_commit": {"sha": MAIN}},
        {"status": "ahead", "merge_base_commit": {"sha": "c" * 40}},
        {"status": "weird", "merge_base_commit": {"sha": RELEASE}},
        {},
    ],
)
def test_the_release_must_be_in_mains_history(tmp_path: Path, compare: dict[str, Any]) -> None:
    fake = FakeGitHub()
    fake.compare = compare
    with pytest.raises(PublishRefused, match="history"):
        publisher(fake).publish(JOB, TOY, result(tmp_path), crash())
    assert fake.writes == []


@pytest.mark.parametrize(
    ("prefix", "code", "error"),
    [
        (f"/repos/{REPO}/compare/", 404, PublishRefused),
        (f"/repos/{REPO}/git/commits/{RELEASE}", 404, PublishRefused),
        (f"/repos/{REPO}/git/commits/{RELEASE}", 422, PublishRefused),
        (f"/repos/{REPO}/compare/", 500, GitHubError),  # not a refusal, but still no write
    ],
)
def test_an_unknown_release_is_refused(
    tmp_path: Path, prefix: str, code: int, error: type[Exception]
) -> None:
    fake = FakeGitHub()
    fake.errors[prefix] = code
    with pytest.raises(error):
        publisher(fake).publish(JOB, TOY, result(tmp_path), crash())
    assert fake.writes == []


def test_the_start_up_check_needs_no_release() -> None:
    fake = FakeGitHub()
    target = publisher(fake).check_target()
    assert (target.repo, target.base, target.base_sha, target.release) == (REPO, "main", MAIN, None)
    assert not any("compare" in p for _, p, _ in fake.calls)


@pytest.mark.parametrize("job", ["0123456789AB", "0123456789a", "0123456789abc", "../x", 12])
def test_the_job_id_is_strict(tmp_path: Path, job: Any) -> None:
    fake = FakeGitHub()
    with pytest.raises(PublishRefused, match="bad job id"):
        publisher(fake).publish(job, TOY, result(tmp_path), crash())
    assert fake.calls == []


def test_the_replay_result_is_shown_and_inert(tmp_path: Path) -> None:
    hostile = "ok @someone fixes #7 ```` </details>![x](https://evil.example/p.png)\x07" + "z" * 900
    fake = FakeGitHub()
    publisher(fake).publish(JOB, TOY, result(tmp_path), crash(), Replay(200, hostile))
    body = fake.pr["body"]
    assert "Replayed the request that crashed against a preview of the fixed app: 200 OK" in body
    for raw in ("@someone", "#7", "\x07", "z" * 600):
        assert raw not in body, raw
    start = body.index("`````text\n")  # a longer fence than the four backticks in the text
    assert "evil.example" in body[start : body.index("\n`````\n", start)]


@pytest.mark.parametrize("status", [99, 600, True, "200"])
def test_a_replay_status_is_an_http_status(status: Any) -> None:
    with pytest.raises(ValueError, match="HTTP status"):
        Replay(status)


def test_the_pr_must_come_back_as_a_draft_on_main(tmp_path: Path) -> None:
    fake = FakeGitHub()
    answer = fake.answer

    def wrong_base(method: str, path: str, body: Any) -> Any:
        reply = answer(method, path, body)
        if path.endswith("/pulls"):
            reply["base"]["ref"] = "release"
        return reply

    fake.answer = wrong_base  # type: ignore[method-assign]
    with pytest.raises(GitHubError, match="not a draft"):
        publisher(fake).publish(JOB, TOY, result(tmp_path), crash())


def test_patches_that_did_not_run_clean_are_not_published(tmp_path: Path) -> None:
    fake = FakeGitHub()
    res = result(tmp_path, runs=(REGRESSED,))
    with pytest.raises(PublishRefused, match="did not run clean"):
        publisher(fake).publish(JOB, TOY, res, crash())
    res.final_diff = None
    with pytest.raises(PublishRefused, match="no patch"):
        publisher(fake).publish(JOB, TOY, res, crash())
    assert fake.calls == []


def test_the_diff_rules_are_checked_again(tmp_path: Path) -> None:
    fake = FakeGitHub()
    res = result(tmp_path)
    res.final_diff = (
        "diff --git a/.github/workflows/ci.yml b/.github/workflows/ci.yml\n"
        "--- a/.github/workflows/ci.yml\n+++ b/.github/workflows/ci.yml\n"
        "@@ -1 +1 @@\n-on: push\n+on: pull_request_target\n"
    )
    with pytest.raises(PublishRefused, match="diff rules"):
        publisher(fake).publish(JOB, TOY, res, crash())
    assert fake.writes == []


def test_model_text_cannot_mention_link_or_break_out_of_its_block(tmp_path: Path) -> None:
    hostile = (
        "Cause: see @pallets/maintainers and @someone, fixes #123, pallets/werkzeug#9, GH-4.\n"
        "```\n</details>![x](https://evil.example/p.png) [click](https://evil.example)\x07\n"
    )
    fake = FakeGitHub()
    publisher(fake).publish(JOB, TOY, result(tmp_path, hostile + GOLD), crash())
    body = fake.pr["body"]
    for raw in ("@pallets", "@someone", "#123", "werkzeug#9", "GH-4", "\x07"):
        assert raw not in body, raw
    start = body.index("````text\n")  # a longer fence than any backtick run in the text
    assert "evil.example" in body[start : body.index("\n````\n", start)]


def test_defuse_and_fence() -> None:
    assert defuse("@a #1 GH-2 x@y.z") == "@​a #​1 GH-​2 x@​y.z"
    assert fenced("a ``` b") == "````text\na ``` b\n````"


def test_crash_text_cannot_break_out_of_its_code_span() -> None:
    # A crafted exception type or function name must not add links, images or hidden text.
    attack = "x`\n\n<img src=https://evil.example/p>\n[link](https://evil.example)`"
    assert "`" not in inline(attack) and "\n" not in inline(attack)
    data = {"exception": {"values": [{"type": attack, "stacktrace": {"frames": [
        {"filename": "a.py", "lineno": 3, "function": attack, "in_app": True}]}}]}}  # fmt: skip
    kind, where = crash_of(data)
    for text in (kind, where):
        assert "`" not in text and "\n" not in text and "\r" not in text


def test_invisible_and_reordering_characters_are_removed() -> None:
    assert defuse("a\u200bb\u202ec\u2066d\ufeffe") == "abcde"
    assert defuse("@a") == "@\u200ba"  # the mention breaker itself is still added


def test_the_token_never_appears_in_errors_or_reprs() -> None:
    def failing(req: urllib.request.Request, timeout: float = 0) -> Reply:
        body = io.BytesIO(json.dumps({"message": f"Bad credentials {TOKEN}"}).encode())
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, body)  # type: ignore[arg-type]

    gh = GitHub(TOKEN, opener=failing)
    with pytest.raises(GitHubError) as info:
        gh.request("GET", "/user")
    assert TOKEN not in str(info.value) and "<token>" in str(info.value)
    assert TOKEN not in repr(gh)


def test_a_token_function_is_called_per_request_and_scrubbed() -> None:
    tokens = iter(["ghs_" + "a" * 36, "ghs_" + "b" * 36])
    seen: list[str] = []

    def failing(req: urllib.request.Request, timeout: float = 0) -> Reply:
        auth = dict(req.header_items())["Authorization"]
        seen.append(auth)
        body = io.BytesIO(json.dumps({"message": f"bad {auth}"}).encode())
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, body)  # type: ignore[arg-type]

    gh = GitHub(lambda: next(tokens), opener=failing)
    for _ in range(2):
        with pytest.raises(GitHubError) as info:
            gh.request("GET", "/x")
        assert "ghs_" not in str(info.value)
    assert seen == ["Bearer ghs_" + "a" * 36, "Bearer ghs_" + "b" * 36]


def test_redirects_are_never_followed() -> None:
    hits: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hits.append(self.path)
            if self.path == "/user":
                self.send_response(302)
                self.send_header(
                    "Location", f"http://127.0.0.1:{self.server.server_port}/elsewhere"
                )
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"{}")

        def log_message(self, *args: Any) -> None:
            return None

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        gh = GitHub(TOKEN, api=f"http://127.0.0.1:{server.server_port}")
        with pytest.raises(GitHubError, match="HTTP 302"):
            gh.request("GET", "/user")
    finally:
        server.shutdown()
    assert hits == ["/user"]  # the redirect target never saw the token


@pytest.mark.parametrize("api", ["https://evil.example", "http://api.github.com.evil.example"])
def test_only_github_is_called(api: str) -> None:
    with pytest.raises(ValueError, match=r"api\.github\.com only"):
        GitHub(TOKEN, api=api)


@pytest.mark.parametrize(
    "path", ["user", "//evil.example/x", "/repos/../x", "/repos/./x", "/repos/..", "/a\\..\\b"]
)
def test_odd_api_paths_are_refused(path: str) -> None:
    with pytest.raises(ValueError, match="bad API path"):
        GitHub(TOKEN, opener=FakeGitHub()).request("GET", path)


@pytest.mark.parametrize("repo", ["../x", "owner/../x", "a/b/c", "owner", "own er/x"])
def test_the_target_must_be_owner_slash_name(repo: str) -> None:
    with pytest.raises(ValueError, match="owner/name"):
        RepoTarget(REPO_ID, repo, "main", "owner")


@pytest.mark.parametrize(
    ("repo_id", "base", "owner"),
    [(0, "main", "owner"), (True, "main", "owner"), (1, "../x", "owner"), (1, "main", "a b")],
)
def test_the_target_is_checked(repo_id: Any, base: str, owner: str) -> None:
    with pytest.raises(ValueError):
        RepoTarget(repo_id, REPO, base, owner)


# --- the server's runner ------------------------------------------------------------------


def test_the_webhook_runner_only_summarizes(tmp_path: Path, monkeypatch: Any) -> None:
    from tracerepro.live import server
    from tracerepro.live.jobs import Job

    res = result(tmp_path)
    monkeypatch.setattr(server, "run_job", lambda *a, **k: res)
    job = Job.new(TOY.id, tmp_path)
    summary = server.b2_runner(None)(job, TOY, payload())  # type: ignore[arg-type]
    assert "pr" not in summary and "publish" not in summary
