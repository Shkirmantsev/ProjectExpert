.DEFAULT_GOAL := help
ifeq ($(OS),Windows_NT)
PYTHON ?= python
else
PYTHON ?= python3
endif

.PHONY: help pi-help pi-up pi-model pi-status pi-reindex pi-doctor pi-down

-include Makefile.harness

help: ## Show the user-facing Project Intelligence commands.
	@$(MAKE) --no-print-directory pi-help

# ---------------------------------------------------------------------------
# Phase 1 v0.8 Project Intelligence Platform targets.
# ---------------------------------------------------------------------------

TARGET ?= .
APPROVAL_TOKEN ?= manual
WIKI_ROOT ?= project-knowledge/wiki
CACHE_ROOT ?= .project-intelligence-cache

platform-init: ## Initialise a target project with the Phase 1 foundation.
	@$(PYTHON) -m pi_platform.cli init-project --target "$(TARGET)"

platform-hydrate: ## Restore the runtime cache from the canonical tree.
	@$(PYTHON) -m pi_platform.cli hydrate --target "$(TARGET)"

platform-materialise: ## Write durable changes back to the canonical tree (approval-gated).
	@$(PYTHON) -m pi_platform.cli materialise --target "$(TARGET)" --approval-token "$(APPROVAL_TOKEN)"

license-gate: ## Run the CI license gate against the dependency inventory.
	@$(PYTHON) -m pi_platform.cli license-gate --target "$(TARGET)"

okf-validate: ## Validate a Wiki bundle against the OKF v0.2 profile.
	@$(PYTHON) -m pi_platform.cli okf-validate --wiki-root "$(WIKI_ROOT)"

version-identity: ## Compute the runtime project version identity.
	@$(PYTHON) -m pi_platform.cli version-identity --target "$(TARGET)"

wal-recover: ## Recover a crashed materialise from the write-ahead log.
	@$(PYTHON) -m pi_platform.cli wal-recover --cache-root "$(CACHE_ROOT)"

platform-test: ## Run the Phase 1 platform regression suite.
	@$(PYTHON) -m unittest discover -s tests -p "test_platform_*.py" -v

# ---------------------------------------------------------------------------
# Phase 10 §49 + §120 quality-gates targets
# ---------------------------------------------------------------------------

eval: ## Run the §49 integration-quality-gates suites.
	@$(PYTHON) -m pi_platform.cli eval

eval-baseline: ## Print the recorded Tier-1 pre-change evaluation baseline.
	@$(PYTHON) scripts/eval_baseline.py show

eval-retrieval: ## Run the v0.8 Tier-3 retrieval evaluation against the golden query set.
	@$(PYTHON) -m pi_platform.cli eval-retrieval

eval-chunk-size-sweep: ## Sweep the v0.8 Tier-3 chunk-size budgets and pick the default.
	@$(PYTHON) -m pi_platform.cli eval-chunk-size-sweep

invariants: ## Run the §120 52-invariant §68 acceptance suite.
	@$(PYTHON) -m pi_platform.cli invariants

metrics-gate: ## Verify the last eval/last.json metrics are within the documented thresholds.
	@$(PYTHON) -m pi_platform.cli metrics-gate

phase-10-test: ## Run the four Phase 10 test modules + adversarial probe coverage in one shot.
	@$(PYTHON) -m unittest tests.test_phase_10_a2a tests.test_phase_10_quality_gates tests.test_phase_10_invariants tests.test_phase_10_schema_migration tests.test_phase_10_adversarial -v

# ---------------------------------------------------------------------------
# One-command Production UX product targets (PR 11, plan §15–§18, §55–§60).
# ---------------------------------------------------------------------------

PI_TARGET ?= $(or $(TARGET),.)
PI_MODEL ?= $(or $(MODEL),gemma-torch)
PI_DEVICE ?= $(or $(DEVICE),auto)
PI_HOST ?= $(or $(HOST),127.0.0.1)
PI_PORT ?= $(or $(PORT),8765)

pi-help: ## Show the user-facing Project Intelligence product commands.
	@echo "Project Intelligence — One-Command Product Surface:"
	@echo "  make pi-up [TARGET=/path/to/repo] [MODEL=gemma-torch|gemma] [DEVICE=auto|cpu|cuda] [SERVE=1]"
	@echo "      Initialise, hydrate, discover sources, build semantic index, and start platform."
	@echo "  make pi-model MODEL=gemma-torch|gemma [TARGET=/path/to/repo]"
	@echo "      Switch active embedding model and atomically activate its vector namespace."
	@echo "  make pi-status [TARGET=/path/to/repo]"
	@echo "      Show active embedding model, profile identity, dense index generation, and readiness."
	@echo "  make pi-reindex [TARGET=/path/to/repo]"
	@echo "      Run incremental source discovery, reconciliation, and index refresh."
	@echo "  make pi-doctor [TARGET=/path/to/repo]"
	@echo "      Run production capability gate and target repository health diagnostics."
	@echo "  make pi-down"
	@echo "      Stop running Project Intelligence product containers."

pi-up: ## Start Project Intelligence against TARGET with MODEL (gemma-torch|gemma) and DEVICE (auto|cpu|cuda).
pi-model: ## Switch MODEL in the active host or Docker deployment without changing canonical knowledge.
pi-status: ## Show model profile and retrieval index status in the active host or Docker deployment.
pi-reindex: ## Refresh indexes in the active host or Docker deployment.
pi-doctor: ## Check production readiness in the active host or Docker deployment.

ifeq ($(DOCKER),1)
pi-up pi-model pi-status pi-reindex pi-doctor: export PI_TARGET_REPO = $(PI_TARGET)
pi-up pi-model: export PI_EMBEDDING_MODEL = $(PI_MODEL)
pi-up pi-model: export PI_EMBEDDING_DEVICE = $(PI_DEVICE)
PRODUCTION_CLI = docker compose --profile production exec -T production python -m pi_platform.cli
pi-up:
	@docker compose --profile production up -d --build
pi-model:
	@docker compose --profile production up -d --force-recreate production
pi-status:
	@$(PRODUCTION_CLI) models status --target /repo
	@$(PRODUCTION_CLI) retrieval-status --target /repo
pi-reindex:
	@$(PRODUCTION_CLI) reindex --target /repo
pi-doctor:
	@$(PRODUCTION_CLI) doctor --target /repo
else
pi-up:
	@$(PYTHON) -m pi_platform.cli start --target "$(PI_TARGET)" --model "$(PI_MODEL)" --device "$(PI_DEVICE)" --host "$(PI_HOST)" --port "$(PI_PORT)" $(if $(filter 1 true yes,$(SERVE)),--serve,)
pi-model:
	@$(PYTHON) -m pi_platform.cli models use "$(PI_MODEL)" --target "$(PI_TARGET)"
	@$(PYTHON) -m pi_platform.cli reindex --target "$(PI_TARGET)"
pi-status:
	@$(PYTHON) -m pi_platform.cli models status --target "$(PI_TARGET)"
	@$(PYTHON) -m pi_platform.cli retrieval-status --target "$(PI_TARGET)"
pi-reindex:
	@$(PYTHON) -m pi_platform.cli reindex --target "$(PI_TARGET)"
pi-doctor:
	@$(PYTHON) -m pi_platform.cli doctor --target "$(PI_TARGET)"
endif

pi-down: ## Stop Project Intelligence production containers.
	-@docker compose --profile production down
