"""The live fix job: its steps, what each outcome does, and the git and cache parts for real."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from tracerepro.agent.pipeline import AgentResult, Attempt
from tracerepro.agent.workbench import TrialRun
from tracerepro.dataset.manifest import Manifest, parse_manifest
from tracerepro.experiment import load_config
from tracerepro.live.fix import AppSettings, FixStopped, LiveFixer
from tracerepro.live.incidents import IncidentManager
from tracerepro.live.preview import ReplayResult, Reply
from tracerepro.live.publisher import PublishRefused
from tracerepro.live.publisher import Replay as PrReplay
from tracerepro.live.server import DEMO_CONFIG
from tracerepro.live.store import MemoryStore

from .test_incidents import demo_store
from .test_sentry_event import app_frame, event

RELEASE = "ab" * 20
DIFF = "--- a/shop/pricing.py\n+++ b/shop/pricing.py\n@@ -1 +1 @@\n-x\n+y\n"


def clean_result(**over: Any) -> AgentResult:
    attempt = Attempt(1, "patch", "clean", reply="The code was wrong.\nFILE: shop/pricing.py",
                      diff=DIFF, tokens=900, check="valid", check_after="passes")  # fmt: skip
    data: dict[str, Any] = {"pipeline": "B", "status": "submitted", "final_diff": DIFF,
                            "final_from": 1, "attempts": [attempt], "tokens_used": 900,
                            "check": "def test_x():\n    pass\n"}  # fmt: skip
    data.update(over)
    return AgentResult(**data)


class FakePublisher:
    def __init__(self, refuse: bool = False) -> None:
        self.calls: list[tuple[str, PrReplay | None]] = []
        self.refuse = refuse

    def publish(self, job: str, manifest: Manifest, result: AgentResult, payload: Any,
                replay: PrReplay | None = None) -> str:  # fmt: skip
        if self.refuse:
            raise PublishRefused("the release is not in main's history")
        self.calls.append((job, replay))
        return "https://github.com/owner/shop/pull/7"


class Fake(LiveFixer):
    """Every Docker, git and model part replaced; the order of the steps is what is tested."""

    def __init__(self, **kw: Any) -> None:
        self.result = kw.pop("result", clean_result())
        self.trial = kw.pop("trial", TrialRun(applied=True, passed=29))
        self.replayed = kw.pop("replayed", ReplayResult(Reply(500, "boom"), Reply(200, "{}")))
        self.calls: list[str] = []
        super().__init__(load_config(DEMO_CONFIG), **kw)

    def prepare(self, release: str) -> Manifest:
        self.calls.append("prepare")
        return parse_manifest({"id": f"live-{release[:12]}", "repo": "owner/shop",
                               "c_bug": release, "python_version": "3.12",
                               "image_tag": f"bug_env:live-{release[:12]}"})  # fmt: skip

    def ensure_image(self, manifest: Manifest) -> bool:
        self.calls.append("image")
        return True

    def baseline(self, manifest: Manifest) -> list[str]:
        self.calls.append("baseline")
        return [f"tests/test_shop.py::test_{n}" for n in range(29)]

    def run_ai(self, job: Any, manifest: Manifest, payload: dict[str, Any]) -> AgentResult:
        self.calls.append("ai")
        assert len(manifest.baseline_pass_set) == 29 and "release" in payload
        return self.result

    def sandbox_check(self, manifest: Manifest, diff: str) -> TrialRun:
        self.calls.append("sandbox")
        return self.trial

    def replay(self, manifest: Manifest, diff: str, request: Any) -> ReplayResult:
        self.calls.append("replay")
        if isinstance(self.replayed, BaseException):
            raise self.replayed
        return self.replayed


def ready_store() -> MemoryStore:
    store = demo_store()
    store.set_project_status(1, "ready", "checked")
    return store


def run(fixer: Fake, tmp_path: Path, **event_over: Any) -> tuple[str, MemoryStore]:
    store = ready_store()
    manager = IncidentManager(store, fixer, root=tmp_path, background=False)
    manager.receive(event(app_frame(), release=RELEASE, **event_over), 1)
    return store.incidents[1]["status"], store


def timeline(store: MemoryStore) -> list[tuple[str, str]]:
    return [(e["step"], e["state"]) for e in store.events if e["step"] not in ("detected", "fix")]


def test_a_full_job_opens_a_draft_pr(tmp_path):
    publisher = FakePublisher()
    status, store = run(Fake(publisher_for=lambda project: publisher), tmp_path)
    assert status == "pr_opened"
    assert timeline(store) == [
        ("build_image", "started"), ("build_image", "succeeded"),
        ("baseline", "started"), ("baseline", "succeeded"),
        ("ai_fix", "started"), ("ai_fix", "succeeded"),
        ("sandbox_tests", "started"), ("sandbox_tests", "succeeded"),
        ("replay", "started"), ("replay", "succeeded"),
        ("publish", "started"), ("publish", "succeeded"),
    ]  # fmt: skip
    messages = {e["step"]: e["message"] for e in store.events if e["state"] == "succeeded"}
    assert messages["baseline"] == "29 of the app's tests pass at the release (two runs)"
    assert messages["replay"] == "fixed: 500 before the fix, 200 after"
    assert store.incidents[1]["pr_url"] == "https://github.com/owner/shop/pull/7"
    [job] = store.jobs.values()
    assert job["diff"] == DIFF and job["tokens"] == 900 and job["state"] == "succeeded"
    assert job["explanation"] == "The code was wrong." and job["crash_check"].startswith("def")
    assert job["replay_result"]["verdict"] == "fixed"
    [(job_id, replay)] = publisher.calls
    assert len(job_id) == 12 and replay == PrReplay(200, "{}")


def test_without_a_publisher_the_job_ends_in_the_preview(tmp_path):
    status, store = run(Fake(), tmp_path)
    assert status == "fixed_preview"
    assert timeline(store)[-1] == ("publish", "skipped")


def test_a_patch_that_did_not_run_clean_stops_after_the_ai(tmp_path):
    failed = clean_result(final_diff=None, final_from=None, status="no_patch")
    fixer = Fake(result=failed, publisher_for=lambda project: FakePublisher())
    status, store = run(fixer, tmp_path)
    assert status == "not_fixed" and fixer.calls[-1] == "ai"
    assert timeline(store)[-1] == ("ai_fix", "failed")
    assert store.events[-2]["message"] == "no patch was submitted"


def test_regressions_in_the_sandbox_stop_the_job(tmp_path):
    trial = TrialRun(applied=True, regressions=("tests/test_shop.py::test_3",))
    status, store = run(Fake(trial=trial), tmp_path)
    assert status == "not_fixed" and timeline(store)[-1] == ("sandbox_tests", "failed")
    assert "tests/test_shop.py::test_3" in store.events[-2]["message"]


def test_a_replay_that_still_crashes_stops_the_job(tmp_path):
    still = ReplayResult(Reply(500, "boom"), Reply(500, "boom"))
    publisher = FakePublisher()
    status, store = run(Fake(replayed=still, publisher_for=lambda project: publisher), tmp_path)
    assert status == "not_fixed" and not publisher.calls
    assert store.jobs[1]["replay_result"]["verdict"] == "still_failing"


def test_a_replay_that_cannot_reproduce_is_reported_not_claimed(tmp_path):
    alone = ReplayResult(Reply(404, "no cart"), Reply(404, "no cart"))
    publisher = FakePublisher()
    status, store = run(Fake(replayed=alone, publisher_for=lambda project: publisher), tmp_path)
    assert status == "pr_opened"
    replay = [e for e in store.events if e["step"] == "replay" and e["state"] == "succeeded"]
    assert "did not crash the app (404)" in replay[0]["message"]
    assert publisher.calls[0][1] == PrReplay(404, "no cart")


def test_a_broken_preview_does_not_condemn_the_fix(tmp_path):
    publisher = FakePublisher()
    status, store = run(
        Fake(replayed=RuntimeError("no network"), publisher_for=lambda project: publisher), tmp_path
    )
    assert status == "pr_opened" and publisher.calls[0][1] is None
    assert ("replay", "failed") in timeline(store)


def test_no_captured_request_skips_the_replay(tmp_path):
    fixer = Fake()
    status, store = run(fixer, tmp_path, request=None)
    assert status == "fixed_preview" and "replay" not in fixer.calls
    assert ("replay", "skipped") in timeline(store)


def test_a_refused_publish_leaves_the_fix_in_the_preview(tmp_path):
    status, store = run(Fake(publisher_for=lambda project: FakePublisher(refuse=True)), tmp_path)
    assert status == "fixed_preview" and timeline(store)[-1] == ("publish", "failed")
    assert "not in main's history" in store.events[-2]["message"]


def test_a_short_release_is_refused(tmp_path):
    fixer = Fake()
    store = ready_store()
    manager = IncidentManager(store, fixer, root=tmp_path, background=False)
    manager.receive(event(app_frame(), release="abcdef1"), 1)
    # Refused before a job is made, so it does not count toward the day's fixes.
    assert store.incidents[1]["status"] == "new" and not fixer.calls and not store.jobs
    assert "not a full commit" in store.events[-1]["message"]


def test_a_stopped_step_says_why(tmp_path):
    class NotInMain(Fake):
        def prepare(self, release: str) -> Manifest:
            raise FixStopped(f"the release {release[:12]} is not in main's history")

    status, store = run(NotInMain(), tmp_path)
    assert status == "not_fixed" and timeline(store) == [("build_image", "started"),
                                                          ("build_image", "failed")]  # fmt: skip
    assert store.events[-2]["message"] == "the release abababababab is not in main's history"


# -- the git part, on a real local repository ---------------------------------------------------


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True,
                          text=True).stdout.strip()  # fmt: skip


@pytest.fixture
def shop_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "shop"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@example.com")
    git(repo, "config", "user.name", "t")
    (repo / "requirements.lock").write_text("fastapi==0.165.1\npytest==9.2.0\n")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "one")
    return repo


class LocalFixer(LiveFixer):
    def __init__(self, repo: Path, work: Path) -> None:
        super().__init__(load_config(DEMO_CONFIG), app=AppSettings(repo="owner/shop", repo_id=77),
                         work_dir=work)  # fmt: skip
        self.repo = repo

    def location(self) -> str:
        return str(self.repo)


def test_prepare_makes_a_live_manifest(shop_repo, tmp_path):
    release = git(shop_repo, "rev-parse", "HEAD")
    manifest = LocalFixer(shop_repo, tmp_path / "work").prepare(release)
    assert manifest.id == f"live-77-{release[:12]}" and manifest.c_fix is None
    assert manifest.image_tag == f"bug_env:live-77-{release[:12]}"  # per repository and release
    lock = manifest.deps_lock_path()
    assert lock is not None and lock.read_text().startswith("fastapi==")


def test_the_image_build_reuses_a_clone_made_with_the_apps_pass(shop_repo, tmp_path, monkeypatch):
    # The builder reads `repos/owner__shop.git`; it must already hold the release, fetched with
    # the App's pass, so a private repository builds and git never goes out without it.
    import docker

    import tracerepro.live.fix as fix_mod

    class NoImages:
        class images:
            @staticmethod
            def get(tag: str) -> None:
                raise docker.errors.ImageNotFound(tag)

    built: list[str] = []
    monkeypatch.setattr(fix_mod, "build_image", lambda m, **kw: built.append(m.id))
    fixer = LocalFixer(shop_repo, tmp_path / "work")
    fixer._client = NoImages()  # type: ignore[assignment]
    release = git(shop_repo, "rev-parse", "HEAD")
    manifest = fixer.prepare(release)
    assert fixer.ensure_image(manifest) is True and built == [manifest.id]
    builder_clone = tmp_path / "work" / "repos" / "owner__shop.git"
    assert git(builder_clone, "cat-file", "-t", release) == "commit"


def test_prepare_refuses_a_commit_outside_main(shop_repo, tmp_path):
    git(shop_repo, "switch", "-q", "-c", "elsewhere")
    (shop_repo / "x.py").write_text("x = 1\n")
    git(shop_repo, "add", ".")
    git(shop_repo, "commit", "-q", "-m", "not on main")
    outside = git(shop_repo, "rev-parse", "HEAD")
    with pytest.raises(FixStopped, match="not in main's history"):
        LocalFixer(shop_repo, tmp_path / "work").prepare(outside)


def test_prepare_refuses_an_unknown_commit_without_local_paths(shop_repo, tmp_path):
    with pytest.raises(FixStopped) as info:
        LocalFixer(shop_repo, tmp_path / "work").prepare("0" * 40)
    assert str(info.value) == "the release 000000000000 is not a commit of owner/shop"


def test_prepare_refuses_a_lock_with_options(shop_repo, tmp_path):
    (shop_repo / "requirements.lock").write_text("--index-url https://evil.example\nx==1\n")
    git(shop_repo, "commit", "-q", "-am", "bad lock")
    with pytest.raises(FixStopped, match="lock rules"):
        LocalFixer(shop_repo, tmp_path / "work").prepare(git(shop_repo, "rev-parse", "HEAD"))


def test_the_baseline_is_cached_per_release(tmp_path):
    fixer = LiveFixer(load_config(DEMO_CONFIG), app=AppSettings(repo="owner/shop", repo_id=77),
                      work_dir=tmp_path, client=object())  # type: ignore[arg-type]  # fmt: skip
    cache = tmp_path / "live" / "baselines" / f"77-{RELEASE}.json"
    cache.parent.mkdir(parents=True)
    cache.write_text(json.dumps({"release": RELEASE, "tests": ["tests/t.py::a"]}))
    manifest = Fake().prepare(RELEASE)
    assert fixer.baseline(manifest) == ["tests/t.py::a"]  # no Docker call: the client is fake


# -- per project (C4) ------------------------------------------------------------------------


def test_each_job_uses_its_projects_settings(tmp_path):
    seen: list[AppSettings] = []

    class Seeing(Fake):
        def prepare(self, release: str) -> Manifest:
            seen.append(self.app)
            return super().prepare(release)

    store = ready_store()
    store.project_rows[1].update(branch="trunk", server_kind="wsgi", app_module="shop.wsgi:app",
                                 health_path="/up", lock_file="locks/prod.txt")  # fmt: skip
    manager = IncidentManager(store, Seeing(), root=tmp_path, background=False)
    manager.receive(event(app_frame(), release=RELEASE), 1)
    [app] = seen
    assert (app.repo, app.repo_id, app.branch, app.server_kind, app.app, app.health_path,
            app.lock) == ("owner/shop", 77, "trunk", "wsgi", "shop.wsgi:app", "/up",
                          "locks/prod.txt")  # fmt: skip
    assert app.cache_id(RELEASE) == f"77-{RELEASE[:12]}"


@pytest.mark.parametrize("status", ["checking", "error"])
def test_a_project_that_is_not_ready_is_not_fixed(tmp_path, status):
    store = demo_store()
    store.set_project_status(1, status, "")
    fixer = Fake()
    IncidentManager(store, fixer, root=tmp_path, background=False).receive(
        event(app_frame(), release=RELEASE), 1)  # fmt: skip
    # Refused before a job is made: nothing is counted toward the day's fixes.
    assert store.incidents[1]["status"] == "new" and fixer.calls == [] and not store.jobs
    assert "not ready" in store.events[-1]["message"]


def test_the_publisher_is_made_for_the_incidents_project(tmp_path):
    projects: list[Any] = []

    def publisher_for(project: Any) -> FakePublisher:
        projects.append(project)
        return FakePublisher()

    status, _ = run(Fake(publisher_for=publisher_for), tmp_path)
    assert status == "pr_opened" and [p.full_name for p in projects] == ["owner/shop"]


def test_a_private_repo_is_cloned_with_a_token_in_the_environment_only(shop_repo, tmp_path):
    calls: list[tuple[list[str], dict[str, str] | None]] = []
    token = "ghs_" + "t" * 36

    class Recording(LocalFixer):
        def __init__(self, repo: Path, work: Path) -> None:
            super().__init__(repo, work)
            self.token_for = lambda app: token

    import tracerepro.dataset.repo as repo_mod

    real = repo_mod._git

    def spy(args: list[str], *, env: dict[str, str] | None = None) -> str:
        calls.append((args, env))
        return real(args, env=env)

    release = git(shop_repo, "rev-parse", "HEAD")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(repo_mod, "_git", spy)
        Recording(shop_repo, tmp_path / "work").prepare(release)
    network = [(a, e) for a, e in calls if "clone" in a or "fetch" in a]
    assert network and all(e and "x-access-token" not in " ".join(a) for a, e in network)
    assert all(token not in " ".join(a) for a, _ in calls)
    config = (tmp_path / "work" / "repos" / "live-77.git" / "config").read_text()
    assert token not in config and "extraHeader" not in config
