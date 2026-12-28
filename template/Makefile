# Fixed entry points. Owned by the scaffold: put project commands in mk/project.mk.

PYTHON ?= python3

# Modules append their own checks to these two lists in mk/modules/*.mk.
VERIFY_CHECKS :=
VERIFY_NETWORK_CHECKS :=

include mk/project.mk
-include mk/modules/*.mk

export SETUP_CMD LINT_CMD TEST_CMD EXTRA_CMD T

.DEFAULT_GOAL := help
.PHONY: help setup lint test extra tasks-check verify verify-offline status task doctor

setup: ## Install what the project needs
	@$(PYTHON) scripts/run_check.py setup

lint: ## Run the project's static checks
	@$(PYTHON) scripts/run_check.py lint

test: ## Run the project's tests
	@$(PYTHON) scripts/run_check.py test

extra:
	@$(PYTHON) scripts/run_check.py extra

tasks-check:
	@$(PYTHON) scripts/tasks.py check

verify: lint test extra tasks-check $(VERIFY_CHECKS) $(VERIFY_NETWORK_CHECKS) ## Prove the work: every check that applies to this project
	@echo "make verify: PASS at $$(git rev-parse --short HEAD 2>/dev/null || echo 'no commit yet')$$(test -z "$$(git status --porcelain 2>/dev/null)" || echo ' plus uncommitted changes')"

verify-offline: lint test extra tasks-check $(VERIFY_CHECKS) ## Same, without the checks that need the network; not enough to merge
	@echo "make verify-offline: PASS$(if $(VERIFY_NETWORK_CHECKS), (not run: $(strip $(VERIFY_NETWORK_CHECKS))))"

status: ## Show open tasks on every branch
	@$(PYTHON) scripts/tasks.py status

task: ## Create a task file: make task T="Short title"
	@$(PYTHON) scripts/tasks.py new "$$T"

doctor: ## Check tools, configuration, and what is still unfinished
	@$(PYTHON) scripts/doctor.py

help: ## Show this list
	@grep -hE '^[a-zA-Z0-9_ -]+:.*?## ' $(MAKEFILE_LIST) | sed "s/^bump-major.*: /bump-<level>: /" | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-20s %s\n", $$1, $$2}'
