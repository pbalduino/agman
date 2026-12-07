.DEFAULT_GOAL := help
PYTHON ?= python3
AGMAN_ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
quote = '$(subst ','"'"',$(1))'
AGMAN = $(PYTHON) $(call quote,$(AGMAN_ROOT)/agman.py) --project $(call quote,$(PROJECT)) $(if $(CONFIG),--config $(call quote,$(CONFIG)),) $(if $(MAX_ITERATIONS),--max-iterations $(call quote,$(MAX_ITERATIONS)),)
REPO_ARG = $(if $(REPO),--repo $(call quote,$(REPO)),)

.PHONY: help test check-project code-agent review-agent agent-pipeline issue-normalizer agent-scheduler agent-watch agent-cleanup select

help:
	@$(PYTHON) $(call quote,$(AGMAN_ROOT)/agman.py) --help
	@echo 'Usage: make code-agent PROJECT=/path/to/repo ISSUE=123 [REPO=owner/name] [ARGS="..."]'
	@echo 'Run offline checks: make test'

check-project:
	@test -n $(call quote,$(PROJECT)) || { echo 'PROJECT is required: PROJECT=/path/to/repo' >&2; exit 2; }

code-agent: check-project
	@test -n $(call quote,$(ISSUE)) || { echo 'ISSUE is required' >&2; exit 2; }
	$(AGMAN) run $(call quote,$(ISSUE)) $(REPO_ARG) $(if $(REVIEW_DELTA),--review-delta $(call quote,$(REVIEW_DELTA)),) $(ARGS)

review-agent: check-project
	@test -n $(call quote,$(PR)) || { echo 'PR is required' >&2; exit 2; }
	$(AGMAN) review-agent $(call quote,$(PR)) $(REPO_ARG) $(ARGS)

agent-pipeline: check-project
	@test -n $(call quote,$(ISSUE)) || { echo 'ISSUE is required' >&2; exit 2; }
	$(AGMAN) agent-pipeline $(call quote,$(ISSUE)) $(REPO_ARG) $(ARGS)

issue-normalizer: check-project
	$(AGMAN) issue-normalizer $(REPO_ARG) $(if $(ISSUE),--issue $(call quote,$(ISSUE)),) $(ARGS)

agent-scheduler: check-project
	$(AGMAN) scheduler $(REPO_ARG) $(if $(WATCH),--watch,) $(ARGS)

agent-watch: check-project
	$(AGMAN) scheduler $(REPO_ARG) --watch --poll-seconds 20 $(ARGS)

agent-cleanup: check-project
	$(AGMAN) agent-cleanup $(REPO_ARG) $(if $(filter 1 true yes,$(APPLY)),--apply,) $(ARGS)

select: check-project
	$(AGMAN) select $(REPO_ARG) $(ARGS)

test:
	$(PYTHON) $(call quote,$(AGMAN_ROOT)/scripts/run_tests.py)
