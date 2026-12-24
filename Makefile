# Makefile of ads-interop.
.DEFAULT_GOAL := help
.PHONY: help check validate consumer-check lint

SHELLCHECK ?= shellcheck

help: ## This help
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z0-9_-]+:.*?## / {printf "\033[36m%-16s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

check: validate consumer-check lint ## Everything CI runs

validate: ## versions.yaml agrees with the Dockerfiles
	@scripts/check-versions.sh

# REQUIREMENTS.md R1. The pattern is split so that this file does not match itself.
CONSUMER := go-a[d]s|adsct[l]
consumer-check: ## Nothing but documentation names a library under test
	@for d in adapters fixtures schemas scripts tests compose.yaml versions.yaml Makefile; do \
		[ ! -e $$d ] || ! grep -rInE '$(CONSUMER)' $$d || { echo "consumer-specific reference found (REQUIREMENTS.md R1)"; exit 1; }; \
	done

lint: ## shellcheck
	@$(SHELLCHECK) scripts/*.sh
