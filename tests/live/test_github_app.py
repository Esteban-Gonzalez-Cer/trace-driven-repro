"""The GitHub App on the Mac (C3), against a fake GitHub: no network, no real key.

Covers: the private key file's rules, the App's 9-minute token, installation tokens limited to
one repository and checked against what GitHub says it granted, renewal before expiry, only the
owner's own repositories listed, the project checks, and the checker that marks projects.
"""

from __future__ import annotations

import base64
import io
import json
import os
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from tracerepro.live import backend
from tracerepro.live.github_app import (
    AppKeyError,
    GitHubApp,
    GitHubAppSettings,
    ProjectChecker,
    ProjectProblem,
    check_project,
    load_private_key,
    sync_repos,
)
from tracerepro.live.publisher import GitHubError
from tracerepro.live.store import MemoryStore, Repo

NOW = 1_800_000_000.0
OWNER = "owner"
INSTALL = 31
SHA = "c" * 40
LOCK = "fastapi==0.165.1\nuvicorn==0.54.0\npytest==9.2.0\nsentry-sdk==3.0.2\n"


def pem(key: Any) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()  # fmt: skip


RSA = rsa.generate_private_key(public_exponent=65537, key_size=2048)
KEY = pem(RSA)


def key_file(tmp_path: Path, text: str = KEY, mode: int = 0o600) -> Path:
    path = tmp_path / "app.pem"
    path.write_text(text)
    path.chmod(mode)
    return path


class Reply(io.BytesIO):
    def __enter__(self) -> Reply:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakeGitHub:
    """GitHub's App API, as far as the backend uses it."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Any, str]] = []
        self.installations: list[dict[str, Any]] = [
            {"id": INSTALL, "account": {"login": OWNER, "type": "User"}},
            {"id": 99, "account": {"login": "some-org", "type": "Organization"}},
        ]
        self.repos: list[dict[str, Any]] = [
            repo(77, "owner/shop"),
            repo(78, "owner/blog", private=True),
            repo(79, "owner/forked", fork=True),
            repo(80, "owner/old", archived=True),
            repo(81, "friend/shared", login="friend"),
        ]
        self.grant: dict[str, Any] = {}
        self.files: dict[str, str] = {"requirements.lock": LOCK, "pyproject.toml": "[project]\n"}
        self.record: dict[str, Any] = {
            "id": 77, "full_name": "owner/shop", "owner": {"login": OWNER, "type": "User"},
            "fork": False, "archived": False,
        }  # fmt: skip
        self.errors: dict[str, int] = {}
        self.tokens = 0

    def __call__(self, req: urllib.request.Request, timeout: float = 0) -> Reply:
        method, path = req.get_method(), req.full_url.removeprefix("https://api.github.com")
        body = json.loads(req.data) if req.data else None  # type: ignore[arg-type]
        auth = dict(req.header_items())["Authorization"].removeprefix("Bearer ")
        self.calls.append((method, path, body, auth))
        for prefix, code in self.errors.items():
            if path.startswith(prefix):
                raise urllib.error.HTTPError(req.full_url, code, "no", {},  # type: ignore[arg-type]
                                             io.BytesIO(b'{"message": "no"}'))  # fmt: skip
        return Reply(json.dumps(self.answer(method, path, body)).encode())

    def answer(self, method: str, path: str, body: Any) -> Any:
        if path.startswith("/app/installations?"):
            return self.installations if "page=1" in path else []
        if method == "POST" and path.endswith("/access_tokens"):
            self.tokens += 1
            asked = body.get("repository_ids")
            reply = {
                "token": f"ghs_{'k' * 30}{self.tokens:06d}",
                "expires_at": "2027-01-15T09:00:00Z",
                "permissions": body["permissions"],
                "repository_selection": "selected" if asked else "all",
            }
            if asked:
                reply["repositories"] = [{"id": i} for i in asked]
            return {**reply, **self.grant}
        if path.startswith("/installation/repositories?"):
            return {"repositories": self.repos if "page=1" in path else []}
        if path == "/repositories/77":
            return self.record
        if path.startswith("/repos/owner/shop/branches/"):
            return {"commit": {"sha": SHA}}
        if path.startswith("/repos/owner/shop/contents/"):
            name = path.removeprefix("/repos/owner/shop/contents/").split("?")[0]
            if name not in self.files:
                raise urllib.error.HTTPError(path, 404, "no", {}, io.BytesIO(b"{}"))  # type: ignore[arg-type]
            data = self.files[name].encode()
            return {"type": "file", "size": len(data), "encoding": "base64",
                    "content": base64.b64encode(data).decode()}  # fmt: skip
        raise AssertionError(f"unexpected call {method} {path}")


def repo(id_: int, name: str, *, login: str = OWNER, private: bool = False,
         fork: bool = False, archived: bool = False) -> dict[str, Any]:  # fmt: skip
    return {"id": id_, "full_name": name, "owner": {"login": login, "type": "User"},
            "private": private, "fork": fork, "archived": archived,
            "default_branch": "main"}  # fmt: skip


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


def make_app(fake: FakeGitHub, clock: Clock | None = None) -> GitHubApp:
    settings = GitHubAppSettings("12345", OWNER, KEY)
    return GitHubApp(settings, opener=fake, clock=clock or Clock())


def store_with_project(**fields: Any) -> MemoryStore:
    store = MemoryStore()
    store.add_project(Repo(77, "owner/shop", OWNER, False, "main", INSTALL),
                      app_module="shop.main:app", **fields)  # fmt: skip
    return store


# -- the private key ------------------------------------------------------------------------


def test_a_private_key_readable_only_by_this_user_is_loaded(tmp_path):
    assert load_private_key(key_file(tmp_path)) == KEY


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o660])
def test_a_key_others_can_read_is_refused(tmp_path, mode):
    with pytest.raises(AppKeyError, match="chmod 600"):
        load_private_key(key_file(tmp_path, mode=mode))


def test_a_link_a_missing_file_or_a_folder_is_refused(tmp_path):
    link = tmp_path / "link.pem"
    link.symlink_to(key_file(tmp_path))
    with pytest.raises(AppKeyError, match="regular file"):
        load_private_key(link)
    with pytest.raises(AppKeyError, match="no file"):
        load_private_key(tmp_path / "missing.pem")
    with pytest.raises(AppKeyError, match="regular file"):
        load_private_key(tmp_path)


def test_only_an_rsa_private_key_is_accepted(tmp_path):
    with pytest.raises(AppKeyError, match="not a PEM private key"):
        load_private_key(key_file(tmp_path, "hello"))
    other = pem(ec.generate_private_key(ec.SECP256R1()))
    with pytest.raises(AppKeyError, match="RSA key"):
        load_private_key(key_file(tmp_path, other))


def test_the_settings_come_from_the_env_file_and_hide_the_key(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"GITHUB_APP_ID=12345\nGITHUB_APP_KEY_FILE={key_file(tmp_path)}\n"
                   f"GITHUB_OWNER={OWNER}\n")  # fmt: skip
    settings = GitHubAppSettings.from_env_file(env)
    assert (settings.app_id, settings.owner) == ("12345", OWNER)
    assert "PRIVATE" not in repr(settings) and "PRIVATE" not in repr(GitHubApp(settings))
    assert "GITHUB_APP_KEY_FILE" not in os.environ  # never put in the environment


@pytest.mark.parametrize(("app_id", "owner"), [("abc", OWNER), ("1", "no spaces"), ("1", "")])
def test_bad_settings_are_refused(app_id, owner):
    with pytest.raises(ValueError):
        GitHubAppSettings(app_id, owner, KEY)


def test_the_backend_runs_without_an_app_but_not_with_half_of_one(tmp_path):
    env = tmp_path / ".env"
    env.write_text("SUPABASE_URL=https://x.supabase.co\n")
    assert backend.load_app(env) is None
    env.write_text("GITHUB_APP_ID=12345\n")
    with pytest.raises(RuntimeError, match=r"GITHUB_OWNER|GITHUB_APP_KEY_FILE"):
        backend.load_app(env)


# -- tokens ---------------------------------------------------------------------------------


def test_the_app_token_is_a_short_rs256_jwt():
    claims = jwt.decode(make_app(FakeGitHub()).app_jwt(), RSA.public_key(), algorithms=["RS256"],
                        options={"verify_exp": False, "verify_iat": False})  # fmt: skip
    assert claims == {"iat": int(NOW) - 60, "exp": int(NOW) + 540, "iss": "12345"}


def test_a_repo_token_is_limited_to_that_repo_and_its_rights():
    fake = FakeGitHub()
    token = make_app(fake).token(INSTALL, 77)
    [(method, path, body, auth)] = fake.calls
    assert (method, path) == ("POST", f"/app/installations/{INSTALL}/access_tokens")
    assert body == {"repository_ids": [77], "permissions": {
        "contents": "write", "pull_requests": "write", "metadata": "read"}}  # fmt: skip
    assert auth.count(".") == 2  # asked with the App's JWT, not another token
    assert token.startswith("ghs_")


@pytest.mark.parametrize(
    "grant",
    [
        {"permissions": {"contents": "write", "administration": "write"}},
        {"permissions": {"metadata": "write"}},
        {"repository_selection": "all"},
        {"repositories": [{"id": 77}, {"id": 78}]},
        {"token": "not-a-token"},
        {"token": "ghs_" + "a" * 30 + " b"},
        {"token": "ghs_" + "a" * 30 + "\r\nX-Evil: 1"},
        {"token": "ghs_" + "a" * 30 + ":"},
        {"token": "ghs_" + "a" * 2001},
        {"token": "ghp_" + "a" * 36},
        {"expires_at": None},
    ],
)
def test_a_token_wider_than_asked_or_malformed_is_not_used(grant):
    fake = FakeGitHub()
    fake.grant = grant
    with pytest.raises(GitHubError):
        make_app(fake).token(INSTALL, 77)


def test_the_long_token_format_is_accepted():
    # GitHub's current installation tokens: about 390 characters, with dots and dashes.
    new = "ghs_" + "Ab3_-." * 64 + "xyz"
    fake = FakeGitHub()
    fake.grant = {"token": new}
    assert make_app(fake).token(INSTALL, 77) == new


def test_tokens_are_reused_then_renewed_before_they_expire():
    fake, clock = FakeGitHub(), Clock()
    app = make_app(fake, clock)
    expiry = datetime.fromisoformat("2027-01-15T09:00:00+00:00").timestamp()  # the fake's
    clock.now = expiry - 3000
    first = app.token(INSTALL, 77)
    assert app.token(INSTALL, 77) == first and fake.tokens == 1
    clock.now = expiry - 599  # within 10 minutes of expiry
    assert app.token(INSTALL, 77) != first and fake.tokens == 2
    assert app.token(INSTALL, 78) and fake.tokens == 3  # another repo, another token


@pytest.mark.parametrize(("install", "repo_id"), [(0, 77), (-1, 77), (INSTALL, 0), (True, 77)])
def test_bad_ids_are_refused_before_asking(install, repo_id):
    fake = FakeGitHub()
    with pytest.raises(ValueError):
        make_app(fake).token(install, repo_id)
    assert fake.calls == []


# -- repositories ---------------------------------------------------------------------------


def test_only_the_owners_own_repos_are_listed():
    fake = FakeGitHub()
    repos = make_app(fake).repos()
    assert [(r.repo_id, r.full_name, r.private, r.installation_id) for r in repos] == [
        (78, "owner/blog", True, INSTALL), (77, "owner/shop", False, INSTALL)]  # fmt: skip
    asked = [c for c in fake.calls if c[1].endswith("/access_tokens")]
    assert [c[1] for c in asked] == [f"/app/installations/{INSTALL}/access_tokens"]  # not org 99
    assert asked[0][2] == {"permissions": {"metadata": "read"}}  # listing needs read only


def test_sync_repos_replaces_the_list_and_says_how_many():
    store = MemoryStore()
    store.repos[5] = {"repo_id": 5}
    assert sync_repos(make_app(FakeGitHub()), store) == "2 repositories synced"
    assert sorted(store.repos) == [77, 78]
    fake = FakeGitHub()
    fake.repos = []
    assert sync_repos(make_app(fake), store).startswith("no repositories")


# -- project checks -------------------------------------------------------------------------


def project(store: MemoryStore) -> Any:
    [p] = store.projects()
    return p


def test_a_good_project_passes_with_a_summary():
    store = store_with_project()
    message = check_project(make_app(FakeGitHub()), project(store))
    assert message == "owner/shop@main (cccccccccccc): 4 pinned packages, uvicorn found"


@pytest.mark.parametrize(
    ("change", "why"),
    [
        ({"record": {"fork": True}}, "is a fork"),
        ({"record": {"archived": True}}, "archived"),
        ({"record": {"full_name": "owner/renamed"}}, "renamed or moved"),
        ({"record": {"owner": {"login": "someone", "type": "User"}}}, "does not belong"),
        ({"files": {"pyproject.toml": "x"}}, "no requirements.lock"),
        ({"files": {"requirements.lock": "fastapi>=1\n", "pyproject.toml": "x"}}, "lock rules"),
        (
            {"files": {"requirements.lock": "pytest==9.2.0\n", "pyproject.toml": "x"}},
            "must pin sentry-sdk, uvicorn",
        ),
        ({"files": {"requirements.lock": LOCK}}, "pyproject.toml or setup.py"),
    ],
)
def test_a_project_that_cannot_be_used_says_why(change, why):
    fake = FakeGitHub()
    if "record" in change:
        fake.record = {**fake.record, **change["record"]}
    if "files" in change:
        fake.files = change["files"]
    with pytest.raises(ProjectProblem, match=why):
        check_project(make_app(fake), project(store_with_project()))


def test_a_wsgi_project_needs_gunicorn():
    store = store_with_project(server_kind="wsgi")
    with pytest.raises(ProjectProblem, match="must pin gunicorn"):
        check_project(make_app(FakeGitHub()), project(store))


def test_a_missing_branch_or_repo_is_explained():
    fake = FakeGitHub()
    fake.errors["/repos/owner/shop/branches/"] = 404
    with pytest.raises(ProjectProblem, match="no branch 'main'"):
        check_project(make_app(fake), project(store_with_project()))
    fake.errors = {"/repositories/77": 404}
    with pytest.raises(ProjectProblem, match="cannot see owner/shop"):
        check_project(make_app(fake), project(store_with_project()))


def test_the_checks_use_a_token_for_that_one_repo():
    fake = FakeGitHub()
    check_project(make_app(fake), project(store_with_project()))
    [ask] = [c for c in fake.calls if c[1].endswith("/access_tokens")]
    assert ask[2]["repository_ids"] == [77]
    reads = [c for c in fake.calls if c[0] == "GET"]
    assert reads and all(c[3].startswith("ghs_") for c in reads)
    assert all(c[0] == "GET" for c in fake.calls if not c[1].endswith("/access_tokens"))


def test_the_checker_marks_projects_ready_or_error():
    store = store_with_project()
    checker = ProjectChecker(store, make_app(FakeGitHub()))
    assert checker.check_once() == 1
    assert (store.project_rows[1]["status"], store.project_rows[1]["status_message"]) == (
        "ready",
        "owner/shop@main (cccccccccccc): 4 pinned packages, uvicorn found",
    )
    assert checker.check_once() == 0  # nothing left to check
    store.project_rows[1]["status"] = "checking"
    fake = FakeGitHub()
    fake.record["fork"] = True
    ProjectChecker(store, make_app(fake)).check_once()
    assert store.project_rows[1]["status"] == "error"


def test_github_being_down_leaves_the_project_checking():
    store = store_with_project()
    fake = FakeGitHub()
    fake.errors["/repositories/77"] = 502
    assert ProjectChecker(store, make_app(fake)).check_once() == 0
    assert store.project_rows[1]["status"] == "checking"


def test_an_edit_during_a_check_is_not_overwritten():
    store = store_with_project()

    class Editing(FakeGitHub):
        def answer(self, method: str, path: str, body: Any) -> Any:
            if path == "/repositories/77":  # the owner saves new settings meanwhile
                store.project_rows[1].update(branch="trunk", updated_at="later")
            return super().answer(method, path, body)

    ProjectChecker(store, make_app(Editing())).check_once()
    assert store.project_rows[1]["status"] == "checking"  # the newer settings get their own check
