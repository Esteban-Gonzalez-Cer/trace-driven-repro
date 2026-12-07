"""Fix jobs (S4), with the preview and replay (S5) and the draft PR (S6), per project (C4).

One job, for one incident of a project that is "ready", in steps the dashboard shows as they
happen (`incident_events`). The project row says where the code is and how it runs (repository,
branch, Python version, lock file, ASGI or WSGI module, health path); every cache is kept per
repository and release (`<repo id>-<sha12>`), so two repositories never share an image, a lock
or a baseline. A private repository is cloned with the GitHub App's one-hour token for it.

1. **build_image**: the crash's release commit must be in the project branch's history (checked
   in a local clone, before anything is built or read from it); the app's lock is read at that
   commit and checked against the harness's lock rules; the image
   `bug_env:live-<repo id>-<sha12>` is built from it with the benchmark's image builder.
2. **baseline**: the app's own tests run twice in the sandbox, at the release; the tests that
   passed both times are the baseline (cached per release). None passing refuses the job, since
   a fix could then break anything unnoticed.
3. **ai_fix**: Pipeline B2 exactly as measured (`live-demo.yaml`), on the crash payload, with
   that baseline as its visible tests. A run without a clean patch ends here.
4. **sandbox_tests**: the submitted patch is applied to a fresh copy and the baseline is run
   again in the sandbox, independently of the pipeline's own runs.
5. **replay**: the request that crashed, sent to the app as released and to the fixed app
   (`preview.py`). "Still failing" ends the job; a replay that cannot reproduce the crash on its
   own is reported as such and does not stop it.
6. **publish**: with publishing on, a draft PR on the project's repository (`publisher.py`, all
   its rules), with the replay result; otherwise the job ends at "fixed in the preview".

Nothing here grades the patch: the app has no maintainers' fix to compare with.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import docker
import docker.errors

from tracerepro.agent.client import Provider
from tracerepro.agent.pipeline import AgentResult
from tracerepro.agent.workbench import AGENT_LIMITS, DockerWorkbench, TrialRun
from tracerepro.dataset.image_builder import build_image
from tracerepro.dataset.lockfile import LockError, parse_lock
from tracerepro.dataset.manifest import PROJECT_ROOT, Manifest, parse_manifest
from tracerepro.dataset.repo import (
    RepoError,
    clone_name,
    ensure_clone,
    fetch_branch,
    github_auth_env,
    is_ancestor,
    show_file,
)
from tracerepro.experiment import WORK_DIR as DEFAULT_WORK_DIR
from tracerepro.experiment import RunConfig
from tracerepro.live.incidents import FixTask
from tracerepro.live.jobs import Job, run_job, short_message, summarize
from tracerepro.live.preview import PREVIEW_PORT, ReplayResult, replay_before_and_after
from tracerepro.live.publisher import (
    GitHubError,
    Publisher,
    PublishRefused,
    explanation_of,
    publishable,
)
from tracerepro.live.publisher import Replay as PrReplay
from tracerepro.live.sentry_event import Replay
from tracerepro.live.store import Project, Store
from tracerepro.sandbox.runner import (
    Workspace,
    create_workspace,
    remove_workspace,
    run_pytest,
)
from tracerepro.sandbox.validator import ApplyStatus, apply_patch


class FixStopped(Exception):
    """A step decided the job cannot go on; the reason goes on the timeline."""


@dataclass(frozen=True)
class AppSettings:
    """A project's app: where it lives and how it runs (from its row on the dashboard)."""

    repo: str
    repo_id: int = 0
    installation_id: int = 0
    private: bool = False
    branch: str = "main"
    python_version: str = "3.12"
    lock: str = "requirements.lock"
    app: str = "app:app"
    server_kind: str = "asgi"
    health_path: str = "/health"
    port: int = PREVIEW_PORT

    @classmethod
    def from_project(cls, project: Project) -> AppSettings:
        return cls(
            repo=project.full_name, repo_id=project.repo_id,
            installation_id=project.installation_id, private=project.private,
            branch=project.branch, python_version=project.python_version,
            lock=project.lock_file, app=project.app_module, server_kind=project.server_kind,
            health_path=project.health_path,
        )  # fmt: skip

    @property
    def key(self) -> str:
        """What the caches are named after: GitHub's number for the repository (a rename keeps
        it), or the name for an app without one (tests)."""
        return str(self.repo_id) if self.repo_id else clone_name(self.repo).lower()

    def cache_id(self, release: str) -> str:
        return f"{self.key}-{release[:12]}"


PublisherFor = Callable[[Project], Publisher]


@dataclass
class _Outcome:
    message: str = ""
    details: dict[str, Any] = field(default_factory=dict)


@contextlib.contextmanager
def step(store: Store, incident: int, name: str, start: str) -> Iterator[_Outcome]:
    """A timeline step: "started", then "succeeded" with the outcome's message, or "failed"."""
    store.add_event(incident, name, "started", start)
    outcome = _Outcome()
    try:
        yield outcome
    except FixStopped as exc:
        store.add_event(incident, name, "failed", str(exc)[:2000])
        raise
    except Exception as exc:
        store.add_event(incident, name, "failed", short_message(exc))
        raise
    store.add_event(incident, name, "succeeded", outcome.message, outcome.details or None)


class LiveFixer:
    """The incident manager's `Fixer`: `fixer(task, store)` returns the incident's final status.

    The Docker, git and model parts are methods, so tests replace them one by one.
    """

    def __init__(
        self,
        config: RunConfig,
        *,
        app: AppSettings | None = None,
        provider: Provider | None = None,
        publisher_for: PublisherFor | None = None,
        token_for: Callable[[AppSettings], str | None] | None = None,
        work_dir: Path = DEFAULT_WORK_DIR,
        client: docker.DockerClient | None = None,
    ) -> None:
        """`app` fixes the app for every job (tests); otherwise each job reads its project.
        `publisher_for` opens draft PRs (None: publishing is off); `token_for` gives the token
        for a private repository's clone (the GitHub App's)."""
        self.config = config
        self._fixed_app = app
        self.app = app or AppSettings(repo="unset/unset")
        self.provider = provider
        self.publisher_for = publisher_for
        self.token_for = token_for
        self.work_dir = work_dir
        self._client = client

    @property
    def client(self) -> docker.DockerClient:
        if self._client is None:
            self._client = docker.from_env()
        return self._client

    @property
    def live_dir(self) -> Path:
        return self.work_dir / "live"

    def _scratch(self) -> Path:
        path = self.live_dir / "tmp" / uuid.uuid4().hex[:12]
        path.mkdir(parents=True)
        return path

    # -- the steps' Docker, git and model parts ---------------------------------------------

    def location(self) -> str:
        """Where the app is cloned from: its address on GitHub, with no token in it."""
        return f"https://github.com/{self.app.repo}.git"

    def _git_env(self) -> dict[str, str] | None:
        token = self.token_for(self.app) if self.token_for is not None else None
        return github_auth_env(token) if token else None

    def prepare(self, release: str) -> Manifest:
        """The live manifest for `release`, refusing a commit outside the branch's history."""
        location = self.location()
        env = self._git_env()
        try:
            name = clone_name(f"live-{self.app.key}")
            git_dir = ensure_clone(location, self.work_dir / "repos", name, [release], env=env)
            branch = fetch_branch(git_dir, location, self.app.branch, env=env)
        except RepoError:  # git's own message names folders on this Mac: not for the dashboard
            raise FixStopped(
                f"the release {release[:12]} is not a commit of {self.app.repo}"
            ) from None
        if not is_ancestor(git_dir, release, branch):
            raise FixStopped(f"the release {release[:12]} is not in {self.app.branch}'s history")
        try:
            text = show_file(git_dir, release, self.app.lock).decode()
            parse_lock(text)
        except (LockError, UnicodeDecodeError) as exc:
            raise FixStopped(f"the app's lock breaks the lock rules: {str(exc)[:200]}") from None
        lock = self.live_dir / "locks" / f"{self.app.key}-{release}.txt"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(text)
        bug = f"live-{self.app.cache_id(release)}"
        return parse_manifest({
            "id": bug, "repo": self.app.repo, "c_bug": release,
            "python_version": self.app.python_version, "image_tag": f"bug_env:{bug}",
            "deps_lock": os.path.relpath(lock, PROJECT_ROOT),
            "notes": "live: the owner's own app; never graded",
        })  # fmt: skip

    def ensure_image(self, manifest: Manifest) -> bool:
        """Build the image unless it exists; whether it was built now.

        The image builder reads the code from its own clone (`repos/<owner>__<name>.git`). That
        clone is made here first, with the App's pass, so the builder finds the release already
        there and never goes to GitHub without it (a private repository would fail)."""
        try:
            self.client.images.get(manifest.image_tag)
            return False
        except docker.errors.ImageNotFound:
            try:
                ensure_clone(self.location(), self.work_dir / "repos", clone_name(manifest.repo),
                             [manifest.c_bug], env=self._git_env())  # fmt: skip
            except RepoError:  # git's own message names folders on this Mac
                raise FixStopped(f"could not read {self.app.repo} at the release") from None
            build_image(manifest, work_dir=self.work_dir, client=self.client)
            return True

    def baseline(self, manifest: Manifest) -> list[str]:
        """The app's tests that pass twice at the release, cached per release."""
        cache = self.live_dir / "baselines" / f"{self.app.key}-{manifest.c_bug}.json"
        if cache.is_file():
            return list(json.loads(cache.read_text())["tests"])
        passed: list[set[str]] = []
        scratch = self._scratch()
        try:
            for n in range(2):
                ws = create_workspace(scratch / f"run-{n}", manifest.image_tag, client=self.client)
                try:
                    run = run_pytest(manifest.image_tag, [], ws, limits=AGENT_LIMITS,
                                     client=self.client)  # fmt: skip
                finally:
                    remove_workspace(ws)
                if run.exitstatus is None:
                    raise FixStopped("the app's tests did not finish at the release")
                passed.append({t for t, o in run.outcomes().items() if o == "passed" and "::" in t})
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        tests = sorted(passed[0] & passed[1])
        if not tests:
            raise FixStopped("no app test passed at the release, so a fix could not be checked")
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"release": manifest.c_bug, "tests": tests}, indent=2) + "\n")
        return tests

    def run_ai(self, job: Job, manifest: Manifest, payload: dict[str, Any]) -> AgentResult:
        return run_job(job, manifest, self.config, payload, provider=self.provider)

    def sandbox_check(self, manifest: Manifest, diff: str) -> TrialRun:
        with DockerWorkbench(manifest, self._scratch(), client=self.client,
                             work_dir=self.work_dir) as bench:  # fmt: skip
            return bench.try_patch(diff)

    def replay(self, manifest: Manifest, diff: str, request: Replay) -> ReplayResult:
        scratch = self._scratch()
        try:
            pristine = create_workspace(scratch / "release", manifest.image_tag, client=self.client)
            fixed = Workspace(scratch / "fixed")
            fixed.root.mkdir()
            fixed.out.mkdir()
            shutil.copytree(pristine.repo, fixed.repo, symlinks=True)
            applied = apply_patch(fixed, diff)
            if applied.status is not ApplyStatus.APPLIED:
                raise FixStopped(f"the patch does not apply for the preview: {applied.message}")
            return replay_before_and_after(manifest.image_tag, pristine.repo, fixed.repo, request,
                                           app=self.app.app, port=self.app.port,
                                           server_kind=self.app.server_kind,
                                           health_path=self.app.health_path,
                                           client=self.client)  # fmt: skip
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    # -- the job ------------------------------------------------------------------------------

    def __call__(self, task: FixTask, store: Store) -> str:
        try:
            return self._fix(task, store)
        except FixStopped:
            return "not_fixed"

    def _project(self, task: FixTask, store: Store) -> Project | None:
        """The incident's project, which must be ready; None when the app is fixed (tests)."""
        if self._fixed_app is not None:
            return None
        project = store.get_project(task.project_id)
        if project is None:
            store.add_event(task.incident_id, "build_image", "failed", "the project was deleted")
            raise FixStopped("no project")
        if project.status != "ready":
            store.add_event(task.incident_id, "build_image", "failed",
                            f"the project is {project.status}, not ready: fix its settings "
                            "first, then retry")  # fmt: skip
            raise FixStopped("project not ready")
        return project

    def _fix(self, task: FixTask, store: Store) -> str:
        incident, crash = task.incident_id, task.crash
        project = self._project(task, store)
        if project is not None:
            self.app = AppSettings.from_project(project)  # fixes run one at a time
        release = crash.release_sha
        if release is None or len(release) != 40:
            store.add_event(incident, "build_image", "failed",
                            "the crash names no full release commit")  # fmt: skip
            raise FixStopped("no release")

        with step(store, incident, "build_image", f"preparing release {release[:12]}") as out:
            manifest = self.prepare(release)
            built = self.ensure_image(manifest)
            out.message = f"{'built' if built else 'reused'} the image {manifest.image_tag}"

        with step(store, incident, "baseline", "running the app's tests at the release") as out:
            tests = self.baseline(manifest)
            out.message = f"{len(tests)} of the app's tests pass at the release (two runs)"
        manifest = replace(manifest, baseline_pass_set=tuple(tests))

        job = Job.new(manifest.id, task.folder)
        with step(store, incident, "ai_fix", "Pipeline B2 is reading the crash") as out:
            result = self.run_ai(job, manifest, crash.payload)
            summary = summarize(result)
            store.update_fix_job(task.job_id, {
                "tokens": int(result.tokens_used),
                "attempts": summary["attempts"],
                "diff": (result.final_diff or "")[:200_000] or None,
                "crash_check": (result.check or "")[:20_000] or None,
                "explanation": explanation_of(result)[:20_000] or None,
            })  # fmt: skip
            reason = publishable(result)
            if reason is not None:
                raise FixStopped(reason)
            assert result.final_diff is not None
            out.message = (f"a patch ran clean on attempt {result.final_from} "
                           f"({result.tokens_used:,} tokens)")  # fmt: skip
            out.details = {"check_reproduced": summary["check_reproduced"],
                           "check_passes_after": summary["check_passes_after"]}  # fmt: skip

        with step(store, incident, "sandbox_tests", "running the app's tests with the fix") as out:
            run = self.sandbox_check(manifest, result.final_diff)
            if not run.clean:
                broken = ", ".join(run.regressions[:5])
                raise FixStopped(run.message or f"tests that passed before now fail: {broken}")
            out.message = f"{run.passed} of {len(tests)} baseline tests pass with the fix"

        replay = self._replay_step(store, task, manifest, result.final_diff)

        if self.publisher_for is None or project is None:
            store.add_event(incident, "publish", "skipped", "publishing is off on this backend")
            return "fixed_preview"
        try:
            with step(store, incident, "publish", "opening a draft pull request") as out:
                publisher = self.publisher_for(project)
                url = publisher.publish(job.id, manifest, result, crash.payload, replay)
                store.update_incident(incident, {"pr_url": url})
                out.message, out.details = "draft pull request opened", {"url": url}
        except (PublishRefused, GitHubError):
            return "fixed_preview"
        return "pr_opened"

    def _replay_step(
        self, store: Store, task: FixTask, manifest: Manifest, diff: str
    ) -> PrReplay | None:
        """Replay the crash; the result for the PR body, or None when there is nothing to show."""
        incident, request = task.incident_id, task.crash.replay
        if request is None:
            store.add_event(incident, "replay", "skipped", "no request was captured with the crash")
            return None
        start = f"replaying {request.method} {request.path} before and after the fix"
        store.add_event(incident, "replay", "started", start)
        try:
            result = self.replay(manifest, diff, request)
        except FixStopped as exc:
            store.add_event(incident, "replay", "failed", str(exc))
            raise
        except Exception as exc:  # the preview's own failure does not condemn the fix
            store.add_event(incident, "replay", "failed", short_message(exc))
            return None
        store.update_fix_job(task.job_id, {"replay_result": result.to_dict()})
        verdict = result.verdict
        if verdict == "still_failing":
            store.add_event(incident, "replay", "failed", result.summary(), result.to_dict())
            raise FixStopped(result.summary())
        state = "failed" if verdict == "preview_failed" else "succeeded"
        store.add_event(incident, "replay", state, result.summary(), result.to_dict())
        after = result.after
        if verdict == "preview_failed" or after.status is None:
            return None
        return PrReplay(after.status, after.body)
