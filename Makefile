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

# OCI label inputs forwarded into every `docker build` via the
# `[docker].build_args` block in pants.toml. Computed lazily (`=`, not
# `:=`) so they only run when an image-building target actually needs
# them — `make lint` shouldn't shell out to git.
#
# BUILD_DATE is intentionally NOT set here: stamping the current second
# into a LABEL invalidates Pants's docker_image action cache on every
# invocation, producing a new image hash and orphaning the previous tag
# as a `<none>` dangling image (5 per build). The CI release workflow
# sets BUILD_DATE itself; locally the Dockerfile default ("unknown") is
# good enough for a label that says "this was built on a laptop". The
# remaining args change at most once per commit, so identical code →
# identical image hash → no dangling.
VERSION = $(shell ./scripts/version.sh)
GIT_SHA = $(shell git rev-parse HEAD 2>/dev/null || echo local)
BUILD_ENV = VERSION="$(VERSION)" GIT_SHA="$(GIT_SHA)"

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
	$(BUILD_ENV) $(PANTS) test ::

.PHONY: test-unit
test-unit: ## Run unit tests only
	$(PANTS) test tests/unit::

.PHONY: test-integration
test-integration: ## Run integration tests (builds docker images first via Pants)
	$(BUILD_ENV) $(PANTS) test tests/integration::

# --- Packaging --------------------------------------------------------------

.PHONY: pex
pex: ## Build all pex_binary artifacts under dist/
	$(PANTS) package src/sales/processes:sales_api_bin \
	                 src/sales/processes:payment_handler_bin \
	                 src/sales/processes:outbox_relay_bin \
	                 src/sales/processes:shipping_dispatcher_bin \
	                 src/sales/processes:migrate_bin

.PHONY: images
images: ## Build the 5 docker images in the local daemon (with OCI labels)
	$(BUILD_ENV) $(PANTS) package $(IMAGES)

.PHONY: package
package: ## Build every packageable target (pex + docker images, with OCI labels)
	$(BUILD_ENV) $(PANTS) package $(PROCESSES_TGT)

.PHONY: version
version: ## Print the version that would be stamped into images
	@./scripts/version.sh; echo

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

.PHONY: prune-images
prune-images: ## Remove dangling (`<none>`) docker images orphaned by prior rebuilds
	@before=$$(docker images -f "dangling=true" -q | wc -l | tr -d ' '); \
	if [ "$$before" -eq 0 ]; then echo "no dangling images"; else \
	  docker image prune -f >/dev/null && echo "removed $$before dangling image(s)"; \
	fi
