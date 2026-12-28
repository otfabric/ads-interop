# The ads-interop-otfabric image, from the repository root:
#   make -f own/go-ads/Makefile image smoke interop secure mqtt
#
# Apart from the top-level Makefile on purpose: this image is not in ADAPTERS
# and not in a release of the harness. Its results go to reports/gate, and
# are never recorded in the functionality matrix.

IMAGE ?= ghcr.io/otfabric/ads-interop-otfabric:dev
REGISTRY ?= ghcr.io/otfabric
# The harness release of the reference images to test against.
VERSION ?= $(shell git tag -l 'v[0-9]*.[0-9]*.[0-9]*' --sort=-v:refname | head -1)
REFERENCES ?= beckhoff-dotnet adslib ads-rs ads-client ads-async plc4x pyads aioads
MQTT_REFERENCES ?= beckhoff-dotnet-mqtt aioads
BASE_REGISTRY ?= docker.io/library
PYTHON ?= python3

# The latest releases of go-ads and of its module for ADS over MQTT, as the workflow builds them.
UPSTREAM ?= https://github.com/otfabric/go-ads.git
UPSTREAM_VERSION ?= $(shell git ls-remote --tags --refs $(UPSTREAM) 'v[0-9]*' | sed 's,.*refs/tags/,,' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$$' | sort -V | tail -1)
UPSTREAM_SHA ?= $(shell git ls-remote --tags $(UPSTREAM) 'refs/tags/$(UPSTREAM_VERSION)^{}' 'refs/tags/$(UPSTREAM_VERSION)' | sort -k2 | tail -1 | cut -f1)
UPSTREAM_MQTT_VERSION ?= $(shell git ls-remote --tags --refs $(UPSTREAM) 'adsmqtt/v[0-9]*' | sed 's,.*refs/tags/adsmqtt/,,' | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$$' | sort -V | tail -1)

export VERSION
export REGISTRY
export GATE = otfabric
export GATE_TABLES = own/go-ads
export ADAPTER_IMAGE_otfabric = $(IMAGE)

.PHONY: image references test smoke interop secure mqtt all

image: ## Build the image from the latest release of the library
	docker build --build-arg BASE_REGISTRY=$(BASE_REGISTRY) --build-arg UPSTREAM_VERSION=$(UPSTREAM_VERSION) --build-arg UPSTREAM_SHA=$(UPSTREAM_SHA) --build-arg UPSTREAM_MQTT_VERSION=$(UPSTREAM_MQTT_VERSION) --build-arg ADAPTER_VERSION=$(UPSTREAM_VERSION) --tag $(IMAGE) --file own/go-ads/Dockerfile .

references: ## Pull the reference images of the harness release
	@for a in $(sort $(REFERENCES) $(MQTT_REFERENCES)); do docker pull --quiet $(REGISTRY)/ads-interop-$$a:$(VERSION); done

test: ## The unit tests of the adapter, as the image build runs them
	cd own/go-ads && test -z "$$(gofmt -l .)" && go vet ./... && go test -race ./...

smoke: ## The container contract. beckhoff-dotnet is the server for the services of the system, and a program at its router
	@BASE_REGISTRY=$(BASE_REGISTRY) $(PYTHON) scripts/selftest.py smoke otfabric beckhoff-dotnet

interop: ## The matrix: with every reference in both roles, and with itself
	@$(PYTHON) scripts/selftest.py matrix otfabric $(REFERENCES)

secure: ## Secure ADS, with every reference that has it
	@$(PYTHON) scripts/selftest.py secure otfabric $(REFERENCES)

mqtt: ## ADS over MQTT, with every reference that has it
	@BASE_REGISTRY=$(BASE_REGISTRY) $(PYTHON) scripts/selftest.py mqtt otfabric $(MQTT_REFERENCES)

all: smoke interop secure mqtt
