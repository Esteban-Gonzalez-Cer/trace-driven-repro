.PHONY: help setup lint fmt typecheck test test-docker build-images validate-gold llm-smoke run-benchmark analyze export-results demo-serve demo-send demo-backend

help:
	@echo "setup         install dev environment and pre-commit hooks"
	@echo "lint          ruff check + format check"
	@echo "fmt           ruff fix + format"
	@echo "typecheck     mypy (strict) on src/"
	@echo "test          full pytest suite (docker tests skip without a daemon)"
	@echo "build-images  build bug_env:{id} images (MANIFESTS=..., BUILD_FLAGS=--no-cache)"
	@echo "validate-gold run gold-patch preflight (CANDIDATES=...); writes manifests and payloads"
	@echo "llm-smoke     real Claude CLI checks: ping, hands-off, max-tokens (uses plan; MODEL=...)"
	@echo "run-benchmark run the agent pipelines and score them (CONFIG=..., uses plan + Docker)"
	@echo "analyze       rebuild results/ tables and figures from benchmark/results (no Docker, no keys)"
	@echo "export-results write benchmark/results from a run folder (RUN=runs/<run_id>)"
	@echo "demo-serve    live demo: webhook receiver on 127.0.0.1:8765 (uses plan + Docker per job)"
	@echo "demo-send     live demo: sign and send werkzeug-3110's payload, then follow the job"
	@echo "demo-backend  live demo: crash intake, incidents, uptime, commands (MEMORY=1: no Supabase)"

setup:
	uv sync
	uv run pre-commit install

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy

test:
	uv run pytest

test-docker:
	uv run pytest -m docker

# Placeholders: exit non-zero so a stub is never mistaken for success.
# MANIFESTS defaults to every benchmark/manifests/*.yaml; e.g.
#   make build-images MANIFESTS=tests/fixtures/tiny_lib/manifest.yaml
build-images:
	uv run python -m tracerepro.dataset.image_builder $(BUILD_FLAGS) $(MANIFESTS)

# CANDIDATES defaults to every benchmark/candidates/*.yaml.
validate-gold:
	uv run python -m tracerepro.dataset.preflight $(CANDIDATES)

# Uses a little of the Claude plan. Never run in CI.
llm-smoke:
	uv run python -m tracerepro.agent.smoke $(if $(MODEL),--model $(MODEL))

# Uses the Claude plan and Docker. CONFIG defaults to the dev-set run.
CONFIG ?= benchmark/configs/dev.yaml
run-benchmark:
	uv run python -m tracerepro.experiment $(CONFIG)

# Reads only benchmark/results/ and the manifests; writes results/.
analyze:
	uv run python -m tracerepro.analysis.report
	@if [ -f benchmark/results/b2.jsonl ]; then \
		uv run python -m tracerepro.analysis.report --name b2 --audit benchmark/audit/b2 \
			--out results/b2 --pair B2 B --also-without starlette-3510 starlette-3520; \
	fi

# Turns a finished run folder (git-ignored) into the small published result files.
export-results:
	@test -n "$(RUN)" || { echo "usage: make export-results RUN=runs/<run_id>"; exit 2; }
	uv run python -m tracerepro.analysis.export $(RUN)

# Live demo (docs/DEMO.md). demo-serve needs DEMO_WEBHOOK_SECRET in .env and the bug's image
# built. demo-backend PUBLISH=1 needs the GitHub App (docs/demo/PROJECTS.md) and opens draft PRs;
# PROJECT=N watches project N's copy on this Mac (HEALTH, default :8100) and runs its traffic.
demo-serve:
	uv run python -m tracerepro.live.server

demo-send:
	uv run python scripts/demo-send.py --wait

demo-backend:
	uv run python -m tracerepro.live.backend $(if $(MEMORY),--memory,) $(if $(FIX),--fix,) $(if $(PUBLISH),--publish,) \
		$(if $(PROJECT),--project-id $(PROJECT) --health-url $(or $(HEALTH),http://127.0.0.1:8100/health),)
