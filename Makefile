# Sales — developer task runner. Thin wrappers around `pants` so common
# workflows are one keystroke. All targets are .PHONY: nothing produces a
# file at the project root.

PANTS ?= pants
COMPOSE_FILE := tests/integration/docker-compose.yml

PROCESSES_TGT := src/sales/processes::
IMAGES := \
  src/sales/processes:sales_api_image \
  src/sales/processes:payment_handler_image \
  src/sales/processes:outbox_relay_image \
  src/sales/processes:shipping_dispatcher_image \
  src/sales/processes:migrate_image

.DEFAULT_GOAL := help

.PHONY: help
help: ## Show this help
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z][a-zA-Z0-9_-]*:.*?## / {printf "  \033[36m%-22s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

# --- Quality gates ----------------------------------------------------------

.PHONY: lint
lint: ## Run linters (ruff check) in check mode
	$(PANTS) lint ::

.PHONY: fmt
fmt: ## Autoformat sources (ruff format)
	$(PANTS) fmt ::

.PHONY: fix
fix: ## Apply autofixable lint findings
	$(PANTS) fix ::

.PHONY: check
check: ## Static type-check (mypy)
	$(PANTS) check ::

# --- Tests ------------------------------------------------------------------

.PHONY: test
test: ## Run all tests (unit + integration)
	$(PANTS) test ::

.PHONY: test-unit
test-unit: ## Run unit tests only
	$(PANTS) test tests/unit::

.PHONY: test-integration
test-integration: ## Run integration tests (builds docker images first via Pants)
	$(PANTS) test tests/integration::

# --- Packaging --------------------------------------------------------------

.PHONY: pex
pex: ## Build all pex_binary artifacts under dist/
	$(PANTS) package src/sales/processes:sales_api_bin \
	                 src/sales/processes:payment_handler_bin \
	                 src/sales/processes:outbox_relay_bin \
	                 src/sales/processes:shipping_dispatcher_bin \
	                 src/sales/processes:migrate_bin

.PHONY: images
images: ## Build the 5 docker images in the local daemon
	$(PANTS) package $(IMAGES)

.PHONY: package
package: ## Build every packageable target (pex + docker images)
	$(PANTS) package $(PROCESSES_TGT)

.PHONY: images-sizes
images-sizes: ## Show built sales-* image sizes
	@docker images --format '{{.Repository}}:{{.Tag}}\t{{.Size}}' | grep '^sales-' | sort

# --- Integration stack ------------------------------------------------------

.PHONY: stack-up
stack-up: images ## Build images and bring the integration stack up (-d)
	docker compose -f $(COMPOSE_FILE) up -d

.PHONY: stack-down
stack-down: ## Tear the integration stack down (removes volumes)
	docker compose -f $(COMPOSE_FILE) down -v

.PHONY: stack-logs
stack-logs: ## Tail logs from the integration stack
	docker compose -f $(COMPOSE_FILE) logs -f

# --- Lockfiles & BUILD maintenance -----------------------------------------

.PHONY: lock
lock: ## Regenerate lockfiles from 3rdparty/python/requirements*.txt
	$(PANTS) generate-lockfiles

.PHONY: tailor
tailor: ## Add/update BUILD targets to match the source tree
	$(PANTS) tailor ::

# --- Composite --------------------------------------------------------------

.PHONY: ci
ci: lint check test ## Lint + type-check + all tests (what CI runs)

.PHONY: clean
clean: ## Remove dist/ and Pants's local pidfile dir
	rm -rf dist/ .pids/
