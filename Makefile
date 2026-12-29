# Makefile of ads-interop.
.DEFAULT_GOAL := help

REGISTRY ?= ghcr.io/otfabric
VERSION  ?= dev
# The registry of the base images of Docker Hub. They are pinned by digest, so
# any mirror gives the same build; the workflows use mirror.gcr.io/library,
# because anonymous pulls from Docker Hub are rate limited.
BASE_REGISTRY ?= docker.io/library
SHELLCHECK ?= shellcheck
PYTHON ?= python3
# Repeats a registry operation that failed on a rate limit, a 5xx or a timeout.
RETRY := scripts/retry.sh

ADAPTERS ?= beckhoff-dotnet adslib ads-rs ads-client ads-async plc4x pyads aioads
# These have ADS over MQTT, for make mqtt. The first has nothing else, so it is not in the matrix.
MQTT_ADAPTERS ?= beckhoff-dotnet-mqtt aioads
IMAGES := $(ADAPTERS) $(filter-out $(ADAPTERS),$(MQTT_ADAPTERS))
image = $(REGISTRY)/ads-interop-$(1)
export REGISTRY VERSION

.PHONY: help check validate unittests own-test consumer-check lint images smoke matrix secure mqtt selftest capabilities \
        functionality functionality-check matrix-check record wire print-adapters release-notes check-release \
        publish-arch publish-manifest digests clean clean-runs FORCE
FORCE:

help: ## This help
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z0-9_%-]+:.*?## / {printf "\033[36m%-18s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

check: validate unittests own-test functionality-check consumer-check lint ## Every check that needs no image

validate: ## versions.yaml agrees with the Dockerfiles, RELEASE.md has notes, the fixtures are valid
	@[ -z "$(REQUIRE_SCHEMA)" ] || $(PYTHON) -c 'import jsonschema' 2>/dev/null \
		|| { echo "REQUIRE_SCHEMA is set, but $(PYTHON) has no jsonschema package: nothing would be checked against schemas/"; exit 1; }
	@scripts/check-versions.sh
	@scripts/release-notes.sh > /dev/null && echo "ok   RELEASE.md has the notes of interop_version"
	@$(PYTHON) scripts/fixture.py check
	@for f in scripts/*.sh scripts/*.py; do case $$f in scripts/test_*|scripts/interop_result.py|scripts/transactions.py) continue;; esac; \
		[ -x $$f ] || { echo "$$f is not executable, but the workflows run it"; exit 1; }; done

functionality-check: ## The functionality matrix is valid and its pages are up to date
	@$(PYTHON) scripts/functionality.py check

functionality: ## Write docs/FUNCTIONALITY.md and the pages of docs/functionality
	@$(PYTHON) scripts/functionality.py render

record: ## Take over the outcomes of the last make matrix into the functionality matrix
	@$(PYTHON) scripts/functionality.py record reports/matrix/results.json
	@$(PYTHON) scripts/functionality.py render

wire: ## Record what the clients send, and the notification intervals, in docs/functionality/wire.json
	@$(PYTHON) scripts/wire.py $(ADAPTERS)
	@$(PYTHON) scripts/functionality.py render

matrix-check: ## The last make matrix has the recorded outcomes
	@$(PYTHON) scripts/functionality.py compare reports/matrix/results.json

unittests: ## Tests of the scripts
	@$(PYTHON) -m unittest discover -q -s scripts -p 'test_*.py'

# The adapters of our own stack have unit tests of their own, each the "test" of its Makefile. They need Go and no
# Docker. SKIP_OWN=1 leaves them out and says so, for a machine without Go.
SKIP_OWN ?=
own-test: ## The unit tests of the adapters under own/ (SKIP_OWN=1 leaves them out)
	@for m in own/*/Makefile; do \
		[ -f $$m ] || continue; \
		if [ -n "$(SKIP_OWN)" ]; then echo "skip $$(dirname $$m): SKIP_OWN is set, its unit tests did not run"; continue; fi; \
		command -v go >/dev/null || { echo "$$(dirname $$m) has unit tests that need Go; SKIP_OWN=1 leaves them out"; exit 1; }; \
		$(MAKE) -s -f $$m test >/dev/null || { echo "FAIL $$(dirname $$m): make -f $$m test"; exit 1; }; \
		echo "ok   $$(dirname $$m): unit tests"; \
	done

# REQUIREMENTS.md R1. The pattern is split so that this file does not match itself.
CONSUMER := go-a[d]s|adsct[l]
consumer-check: ## Nothing but documentation names a library under test; own/ and its entry in versions.yaml are the exception
	@for d in adapters fixtures schemas scripts tests compose.yaml Makefile; do \
		[ ! -e $$d ] || ! grep -rInE '$(CONSUMER)' $$d || { echo "consumer-specific reference found (REQUIREMENTS.md R1)"; exit 1; }; \
	done
	@! awk '/^[^ #]/ { own = /^own_implementations:/ } !own && !/^#/' versions.yaml | grep -nE '$(CONSUMER)' \
		|| { echo "consumer-specific reference found in versions.yaml outside own_implementations (REQUIREMENTS.md R1)"; exit 1; }
	@echo "ok   nothing names a library under test"

lint: ## shellcheck
	@$(SHELLCHECK) scripts/*.sh adapters/*/*.sh

images: $(addprefix image-,$(IMAGES)) ## Build every adapter image for this machine

image-%: FORCE ## Build one adapter image, e.g. image-adslib
	@$(RETRY) docker build --build-arg BASE_REGISTRY=$(BASE_REGISTRY) --build-arg ADAPTER_VERSION=$(VERSION) \
		--tag $(call image,$*):$(VERSION) --file adapters/$*/Dockerfile .

smoke: ## The container contract, for every adapter
	@BASE_REGISTRY=$(BASE_REGISTRY) $(PYTHON) scripts/selftest.py smoke $(IMAGES)

matrix: ## Every client against every server
	@$(PYTHON) scripts/selftest.py matrix $(ADAPTERS)

secure: ## Secure ADS, for the adapters that have it
	@$(PYTHON) scripts/selftest.py secure $(ADAPTERS)

mqtt: ## ADS over MQTT, for the adapters that have it
	@BASE_REGISTRY=$(BASE_REGISTRY) $(PYTHON) scripts/selftest.py mqtt $(MQTT_ADAPTERS)

selftest: smoke matrix secure mqtt ## smoke, matrix, secure and mqtt

smoke-%: FORCE ## The container contract for one adapter, e.g. smoke-adslib
	@BASE_REGISTRY=$(BASE_REGISTRY) $(PYTHON) scripts/selftest.py smoke $*

# For a look by hand: nothing is published to the host, and the container goes with Ctrl-C.
run-%: FORCE ## Start the server of one adapter in the foreground, e.g. run-adslib
	@docker run --rm --init --read-only --tmpfs /run/ads-interop:uid=10001 $(call image,$*):$(VERSION) server

print-adapters: ## The adapters of a release, on one line
	@echo $(IMAGES)

release-notes: ## The notes of interop_version in RELEASE.md, as a release publishes them
	@scripts/release-notes.sh

check-release: check ## What a release checks before it pushes, on the results of the last make selftest of this machine
	@scripts/release-results.py check "$$(git rev-parse HEAD)" $(ARCH) reports

# Only what a run of this harness made: containers named <RUN_PREFIX>-<pid>-..., and the networks of that name that
# carry its label. It ends a run that is still going on this machine, so it is no part of clean.
RUN_PREFIX ?= ads-interop
clean-runs: ## Remove the containers and networks that an interrupted run left (ends a run in progress)
	@docker ps -aq --filter 'name=^/?$(RUN_PREFIX)-[0-9]+-' | xargs -r docker rm -f >/dev/null
	@docker network ls -q --filter label=ads-interop=1 --filter 'name=^$(RUN_PREFIX)-[0-9]+$$' | xargs -r docker network rm >/dev/null
	@echo "ok   nothing of a run of $(RUN_PREFIX) is left"

capabilities: ## The capability document of every adapter
	@for a in $(IMAGES); do docker run --rm $(call image,$$a):$(VERSION) print-capabilities || exit 1; done

# One adapter on another upstream version than its pin, tested with the others
# at their pins.
CANDIDATE_VERSION ?=
CANDIDATE_SHA     ?=
candidate-%: FORCE ## Test one adapter on CANDIDATE_VERSION, e.g. candidate-ads-rs CANDIDATE_VERSION=0.5.0
	@test -n "$(CANDIDATE_VERSION)" || { echo "CANDIDATE_VERSION=<upstream version> is required"; exit 2; }
	@$(RETRY) docker build --build-arg BASE_REGISTRY=$(BASE_REGISTRY) --build-arg ADAPTER_VERSION=candidate \
		--build-arg UPSTREAM_VERSION=$(CANDIDATE_VERSION) --build-arg UPSTREAM_SHA=$(CANDIDATE_SHA) \
		--tag $(call image,$*):candidate --file adapters/$*/Dockerfile .
	@for a in $(filter-out $*,$(IMAGES)); do docker tag $(call image,$$a):$(VERSION) $(call image,$$a):candidate || exit 1; done
	@VERSION=candidate BASE_REGISTRY=$(BASE_REGISTRY) $(PYTHON) scripts/selftest.py smoke $*
	@$(if $(filter $*,$(ADAPTERS)),VERSION=candidate $(PYTHON) scripts/selftest.py matrix $(ADAPTERS),:)
	@$(if $(filter $*,$(MQTT_ADAPTERS)),VERSION=candidate BASE_REGISTRY=$(BASE_REGISTRY) $(PYTHON) scripts/selftest.py mqtt $(MQTT_ADAPTERS),:)

# The release workflow builds and tests on an amd64 and on an arm64 runner,
# pushes what it tested as <image>:<version>-<arch>, and joins the two.
ARCH  ?= $(shell uname -m | sed -e 's/^x86_64$$/amd64/' -e 's/^aarch64$$/arm64/')
ARCHS := amd64 arm64

# What an unfinished release pushed: a run that is started again has a build of its own.
BUILD ?= $(VERSION)

publish-arch: ## Push the images of this machine as :$(BUILD)-$(ARCH) (release workflow)
	@echo "$(VERSION)" | grep -qE '^v[0-9]+\.[0-9]+\.[0-9]+$$' || { echo "VERSION must be vX.Y.Z"; exit 2; }
	@for a in $(IMAGES); do \
		got=$$(docker image inspect --format '{{.Architecture}}' $(call image,$$a):$(VERSION)) || exit 1; \
		[ "$$got" = "$(ARCH)" ] || { echo "$$a:$(VERSION) is $$got, not $(ARCH)"; exit 1; }; \
		docker tag $(call image,$$a):$(VERSION) $(call image,$$a):$(BUILD)-$(ARCH) || exit 1; \
		$(RETRY) docker push --quiet $(call image,$$a):$(BUILD)-$(ARCH) || exit 1; \
	done

publish-manifest: ## Join the images of both architectures into :$(VERSION), which is never replaced (release workflow)
	@for a in $(IMAGES); do \
		scripts/join-images.sh $(call image,$$a):$(VERSION) \
			$(foreach arch,$(ARCHS),$(call image,$$a):$(BUILD)-$(arch)) || exit 1; \
	done

digests: ## "<adapter> <digest>" of the published images of VERSION
	@for a in $(IMAGES); do \
		d=$$($(RETRY) docker buildx imagetools inspect $(call image,$$a):$(VERSION) --format '{{.Manifest.Digest}}') || exit 1; \
		echo "$$a $$d"; \
	done

clean: ## Remove the local images and reports
	@for a in $(IMAGES); do docker rmi $(call image,$$a):$(VERSION) 2>/dev/null || true; done
	@rm -rf reports
