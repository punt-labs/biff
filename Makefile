.PHONY: help test lint type mdlint check check-oo update-oo check-coupling update-coupling check-suppressions update-suppressions check-layers update-layers report format build install clean depot lock-clean fuzz prob prob-session prfaq clean-tex

.DEFAULT_GOAL := help
# Plain "=" so an environment value such as LAYERS_BASE=--allow-config-change
# cannot waive a gate; only the command line or the CI step sets these.
OO_BASE =
COUPLING_BASE =
OO_UPDATE = update
COUPLING_UPDATE = update
SUPPRESSION_BASE =
LAYERS_BASE =
DESIGN_BASE ?= origin/main
override DESIGN_BASE := $(value DESIGN_BASE)
# A separate line: make 3.81 (macOS) ignores "export" in "override export".
export DESIGN_BASE

.PHONY: check-design design-rings

# A TOML file whose layer table both scans use instead of the configured one.
# CI sets it to the merge base's pyproject.toml for a pull request labelled
# `layers-policy-change`: a relabel would otherwise turn imports already on
# main into layer findings, which the layers gate guards.  Every other
# gate-capable rule still blocks.
DESIGN_LAYERS ?=

check-design: ## Fail on a design finding this branch adds against DESIGN_BASE
	uv run oo-ratchet design check --base-ref "$${DESIGN_BASE}" $(if $(DESIGN_LAYERS),--layers "$(DESIGN_LAYERS)")

design-rings: ## Report the four-ring layering advisories; never part of check
	uv run oo-ratchet design list --layers .punt-labs/oo-ratchet/rings.toml

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "  %-12s %s\n", $$1, $$2}'

test: ## Run the default suite (unit + integration)
	uv run pytest

hooks: ## Install the repository's pre-commit and pre-push test hooks
	@if path=$$(git config --get core.hooksPath) && [ "$$path" != .githooks ]; then \
		echo "core.hooksPath already set to $$path; chain .githooks manually" >&2; exit 1; \
	fi
	git config --local core.hooksPath .githooks

test-changed: ## Run default tests affected by staged paths (pre-commit)
	uv run python tools/test_changed.py

test-push: test ## Run the pre-push gate

test-unit: ## Run the default suite without the integration directory
	uv run pytest --ignore=tests/test_integration

test-integration: ## Run in-process MCP integration tests
	uv run pytest tests/test_integration

test-subprocess: ## Run real biff subprocesses over stdio
	uv run pytest -m 'subprocess and not quarantine'

test-nats-local: ## Run MCP and relay tests over a local nats-server
	uv run pytest -m 'nats_local and not quarantine'

.PHONY: test-devin test-devin-hooks test-devin-mail test-devin-talk test-devin-opencode
.PHONY: prob-devin prob-devin-controls test-devin-wheel check-devin-inputs

.PHONY: check-devin-install test-devin-install test-devin-rollback
check-devin-install: ## Compare the signed-in local link and Biff installation without changing either
	@.venv/bin/python -B -m tools.devin_deployment

test-devin-install: ## Check linked sources, receipts, selective removal and profile preservation
	uv run --locked --extra dev pytest tests/test_devin_deployment.py tests/test_harness_install.py \
		tests/test_devin_install.py tests/test_proxy_profile.py tests/test_installer_acceptance.py

test-devin-rollback: installer-wheels ## Rehearse a local link change against the wheel CLI in a disposable home
	$(INSTALLER_ENV)/bin/python -I -B tests/devin_rollback.py

test-devin: test-devin-hooks test-devin-mail test-devin-talk test-devin-opencode ## Run private Devin checks without a signed-in account

test-devin-hooks: ## Exercise the packaged Devin hooks, registration and reconnects
	@command -v mcp-proxy >/dev/null || { echo "Missing mcp-proxy on PATH" >&2; exit 1; }
	uv run --locked --extra dev pytest tests/test_devin_*.py tests/test_plugins/test_devin_*.py \
		tests/test_daemon/test_session_admission.py tests/test_plugins/test_daemon_hooks.py \
		tests/test_daemon/test_hook_session_open.py tests/test_daemon/test_claude_end_review.py \
		'tests/test_harness_catalog.py::test_isolated_release[devin]'

.PHONY: devin-peer-deps
devin-peer-deps:
	@command -v mcp-proxy >/dev/null || { echo "Missing mcp-proxy on PATH" >&2; exit 1; }
	npm ci --prefix plugins/opencode --ignore-scripts --no-audit --no-fund

test-devin-mail: devin-peer-deps ## Exercise two Devin launches and four accounts on a private daemon
	uv run --locked --extra dev node --experimental-strip-types plugins/opencode/test/devin-mail.mjs

test-devin-talk: devin-peer-deps ## Check two-way Talk, private wall notices and mail over loopback NATS
	@command -v nats-server >/dev/null || { echo "Missing nats-server on PATH" >&2; exit 1; }
	uv run --locked --extra dev node --experimental-strip-types plugins/opencode/test/devin-mail.mjs --talk

test-devin-opencode: plugin-quality-deps devin-peer-deps ## Exercise the installed OpenCode peer using a local test model
	npm --prefix plugins/opencode run check
	npm --prefix plugins/opencode test
	BIFF_TEST_PEER=1 BIFF_TEST_NATS=1 uv run npm --prefix plugins/opencode run test:installed

prob-devin: ## Check the session and proxy registration models and their negative controls
	$(MAKE) fuzz prob SPEC=docs/specs/proxy-registration.tex
	$(MAKE) prob-session
	$(MAKE) prob-devin-controls

prob-devin-controls:
	uv run python tests/fixtures/devin_models.py "$(PROBCLI)" "$(PROB_LOG_DIR)"

test-docker: ## Build the relay image and run tests against it
	uv run pytest -m 'nats_docker and not quarantine'

test-e2e: test-wheel test-nats-local ## Run installed-wheel and local NATS end-to-end tests

test-nightly: ## Run broader credential-free suites, reporting every suite
	@status=0; for suite in test-subprocess test-nats-local; do \
		$(MAKE) --no-print-directory $$suite || status=1; \
	done; exit $$status

test-quarantine: ## List quarantines; an empty selection is expected
	@uv run pytest --collect-only -m quarantine || [ "$$?" = 5 ]

test-live: ## Run hosted NATS tests (requires BIFF_TEST_NATS_URL and auth)
	@test -n "$${BIFF_TEST_NATS_URL:-}" -a -n "$${BIFF_TEST_NATS_TOKEN:-}$${BIFF_TEST_NATS_NKEYS_SEED:-}$${BIFF_TEST_NATS_CREDS:-}" || { echo "Set BIFF_TEST_NATS_URL and one BIFF_TEST_NATS_* auth variable" >&2; exit 1; }
	uv run pytest -m 'nats_hosted and not stress and not quarantine'

test-stress: ## Run hosted NATS scale tests (same prerequisites as test-live)
	@test -n "$${BIFF_TEST_NATS_URL:-}" -a -n "$${BIFF_TEST_NATS_TOKEN:-}$${BIFF_TEST_NATS_NKEYS_SEED:-}$${BIFF_TEST_NATS_CREDS:-}" || { echo "Set BIFF_TEST_NATS_URL and one BIFF_TEST_NATS_* auth variable" >&2; exit 1; }
	uv run pytest -m 'stress and not quarantine'

test-systemd: ## Run biffd under a real systemd user unit (Linux with a user manager)
	uv run pytest -m 'systemd_user and not quarantine'

test-channels: ## Drive a real interactive claude in tmux and watch channel events arrive
	uv run pytest -m 'claude_channels and not quarantine'

test-agent: ## Drive real Claude sessions through biff (requires ANTHROPIC_API_KEY)
	@test -n "$${ANTHROPIC_API_KEY:-}" || { echo "Set a scoped ANTHROPIC_API_KEY" >&2; exit 1; }
	uv run pytest -m 'sdk and not quarantine'

.PHONY: hooks test-changed test-push test-unit test-integration test-subprocess test-nats-local test-docker test-e2e test-nightly test-quarantine test-live test-stress test-systemd test-channels test-agent

smoke-release: ## Build a wheel and smoke-test it installed in a clean environment
	rm -rf .tmp/smoke-dist
	uv build --all-packages --wheel --out-dir .tmp/smoke-dist
	bash scripts/smoke-release.sh candidate "$$(uv version --short)" .tmp/smoke-dist/*.whl

PUNT_KIT ?= $(dir $(abspath $(shell git rev-parse --git-common-dir)))../punt-kit
INSTALLER_ENV := .tmp/installer-acceptance

installer-wheels: ## Build and install the acceptance CLI once (warm uv cache required)
	rm -rf .tmp/smoke-dist
	uv build --offline --all-packages --wheel --out-dir .tmp/smoke-dist
	uv venv --offline --clear --python 3.13 $(INSTALLER_ENV)
	UV_PROJECT_ENVIRONMENT=$(INSTALLER_ENV) uv sync --offline --frozen --no-dev --no-install-workspace
	uv pip install --offline --no-deps --compile-bytecode --python $(INSTALLER_ENV)/bin/python .tmp/smoke-dist/*.whl
	uv pip check --offline --python $(INSTALLER_ENV)/bin/python

test-installer-acceptance: installer-wheels ## Run Punt Kit installer fixtures on Linux with strace
	$(INSTALLER_ENV)/bin/python "$(PUNT_KIT)/tools/check_installer.py" --rediscover -- $(INSTALLER_ENV)/bin/python tools/installer_acceptance/adapter.py

test-installer-core: installer-wheels ## Bootstrap with real offline uv and probe a private biffd on Linux
	$(INSTALLER_ENV)/bin/python -I -B tests/installer_core_smoke.py

DEVIN_TREES := plugins/devin plugins/opencode tools/plugin-quality/fixture-tools.mts
DEVIN_INPUTS := $(DEVIN_TREES) packages src pyproject.toml uv.lock README.md LICENSE
DEVIN_FIXTURE := $(INSTALLER_ENV)/fixture

check-devin-inputs: ## Refuse dirty package or archive inputs before building the candidate
	@files=$$(git status --porcelain --untracked-files=all -- $(DEVIN_INPUTS)) || \
		{ echo "Cannot check Devin candidate inputs" >&2; exit 1; }; \
		test -z "$$files" || { echo "Uncommitted Devin candidate inputs:" >&2; echo "$$files" >&2; exit 1; }

test-devin-wheel: check-devin-inputs ## Verify committed plugin sources against offline installed wheels
	@set -eu; revision=$$(git rev-parse --verify HEAD); echo "Candidate: $$revision"; \
		$(MAKE) installer-wheels; \
		$(MAKE) check-devin-inputs; \
		test "$$(git rev-parse HEAD)" = "$$revision"; \
		git archive --output=$(INSTALLER_ENV)/devin.tar "$$revision" $(DEVIN_TREES)
	shasum -a 256 .tmp/smoke-dist/*.whl $(INSTALLER_ENV)/devin.tar
	mkdir -p $(DEVIN_FIXTURE)/.venv
	tar -xf $(INSTALLER_ENV)/devin.tar -C $(DEVIN_FIXTURE)
	ln -s ../../bin $(DEVIN_FIXTURE)/.venv/bin
	npm --prefix $(DEVIN_FIXTURE)/plugins/opencode ci --offline --ignore-scripts --no-audit --no-fund
	@set -eu; export PATH="$(CURDIR)/$(INSTALLER_ENV)/bin:$$PATH"; \
		for binary in biff biffd mcp-proxy nats-server node; do command -v "$$binary" || \
			{ echo "Missing $$binary" >&2; exit 1; }; done; \
		for mode in --local --talk; do \
			node --experimental-strip-types $(DEVIN_FIXTURE)/plugins/opencode/test/devin-mail.mjs "$$mode"; \
		done

.PHONY: smoke-release installer-wheels test-installer-acceptance test-installer-core

test-wheel: smoke-release ## Run the installed CLI and MCP round-trip against a freshly built wheel

# pytest-cov conflicts with beartype's import hooks, so drive coverage directly.
coverage: ## Test line and branch coverage with an HTML report
	uv run coverage run -m pytest
	uv run coverage html
	uv run coverage report

coverage-ci: ## Test line and branch coverage with a CI XML report
	uv run coverage run -m pytest
	uv run coverage xml
	uv run coverage report

.PHONY: test-wheel coverage coverage-ci

# The docstring scan names every distribution source tree, so a removed or renamed package fails
# the scan instead of dropping out of a glob.
PACKAGE_SRC := packages/punt-biff-claude-code/src packages/punt-biff-cli/src packages/punt-biff-client/src packages/punt-biff-daemon/src packages/punt-biff-harness/src packages/punt-biff-testing/src packages/punt-biff-wire/src

lint: check-comments check-docstrings check-dead ## Lint and format check (ruff + shellcheck)
	uv run ruff check .
	uv run ruff format --check .
	shellcheck plugin/hooks/*.sh install.sh scripts/*.sh plugins/devin/scripts/*.sh .githooks/*
	uv run python -c 'import json, subprocess; hook = json.load(open("plugins/devin/hooks.json"))["SessionStart"][0]["hooks"][0]["command"]; subprocess.run(["shellcheck", "--shell=sh", "-"], input=hook, text=True, check=True)'

check-comments: ## Reject commented-out code and tracker references in Python prose
	uv run ruff check --select ERA001 src tests tools packages
	uv run python tools/check_python_docs.py comments src tests tools packages

check-docstrings: ## Check public Python docstrings and documented argument names
	uv run ruff check --select D,D401 --ignore D105,D107,D417 src/ $(PACKAGE_SRC)
	uv run python tools/check_python_docs.py docstrings src/ $(PACKAGE_SRC)

check-dead: ## Reject code nothing in src/biff calls (vulture; allowlist in pyproject.toml)
	uv run vulture

build-api-docs: ## Build and verify the generated Python API reference
	uv run --group docs mkdocs build --strict
	uv run python tools/check_python_docs.py api .tmp/api-site/objects.inv

.PHONY: check-comments check-docstrings check-dead build-api-docs

type: ## Type check with mypy and pyright
	uv run mypy src/ tests/ tools/ packages/
	uv run pyright

# Keep this pin equal to the cli2 version bundled by the markdownlint-cli2-action
# tag in .github/workflows/docs.yml.
MARKDOWNLINT_CLI := markdownlint-cli2@0.24.1

mdlint: ## Lint markdown files (matches .github/workflows/docs.yml)
	npx --yes $(MARKDOWNLINT_CLI) "**/*.md" "#node_modules"

check: lint type mdlint test check-oo check-coupling check-suppressions check-layers check-design check-plugins ## Run all quality gates

.PHONY: check-plugins plugin-quality-deps check-plugin-devin check-plugin-pi check-plugin-opencode
check-plugins: check-plugin-devin check-plugin-pi check-plugin-opencode ## Verify all TypeScript adapters and their packed files

plugin-quality-deps:
	npm ci --prefix tools/plugin-quality --ignore-scripts --no-audit --no-fund

check-plugin-devin: PLUGIN_DIR = tools/plugin-quality
check-plugin-pi: PLUGIN_DIR = plugins/pi
check-plugin-opencode: PLUGIN_DIR = plugins/opencode
check-plugin-devin check-plugin-pi check-plugin-opencode: plugin-quality-deps
	$(if $(filter-out check-plugin-devin,$@),npm ci --prefix $(PLUGIN_DIR) --ignore-scripts --no-audit --no-fund)
	npm --prefix $(PLUGIN_DIR) run conformance
	npm --prefix $(PLUGIN_DIR) run format:check
	npm --prefix $(PLUGIN_DIR) run lint
	npm --prefix $(PLUGIN_DIR) run typecheck
	# Coverage runs the required npm test script, including the empty-suite check.
	npm --prefix $(PLUGIN_DIR) run coverage

.PHONY: handoff-runtime handoff-runtime-npm-cache
handoff-runtime: ## Install the pinned offline runtime for Ethos handoff checks
	./scripts/install-handoff-runtime.sh

handoff-runtime-npm-cache:
	npx --yes --package=$(MARKDOWNLINT_CLI) -- node --version
	npm ci --prefix tools/plugin-quality --ignore-scripts --no-audit --no-fund
	npm ci --prefix plugins/pi --ignore-scripts --no-audit --no-fund
	npm ci --prefix plugins/opencode --ignore-scripts --no-audit --no-fund

check-oo: ## Check the OO must-improve ratchet
	uv run oo-ratchet oo check $(OO_BASE)

update-oo: ## Update touched OO baseline entries
	uv run oo-ratchet oo $(OO_UPDATE) $(OO_BASE)

check-coupling: ## Check for coupling and cohesion regressions
	uv run oo-ratchet coupling check $(COUPLING_BASE)

update-coupling: ## Update the coupling baseline with the full import graph
	uv run oo-ratchet coupling $(COUPLING_UPDATE) $(COUPLING_BASE)

check-suppressions: ## Check for new lint and type suppressions
	uv run oo-ratchet suppressions check $(SUPPRESSION_BASE)

update-suppressions: ## Update the suppression baseline for the full source tree
	uv run oo-ratchet suppressions update

# The layer contract covers every folder of the biff namespace.
check-layers: ## Check package imports against the DES-088 layers
	uv run oo-ratchet layers check $(LAYERS_BASE)

update-layers: ## Shrink the layer baseline (adopts it on first run)
	uv run oo-ratchet layers update

report: ## Advisory design diagnostics (non-failing)
	-uv run oo-ratchet design list

PROBCLI ?= $(HOME)/Applications/ProB/probcli
PROB_SETSIZE ?= 2
PROB_MAXINT ?= 4
PROB_TIMEOUT ?= 60000
PROB_WALL_TIMEOUT ?=
PROB_LOG_DIR ?= .tmp/prob
fuzz: ## Type-check a Z spec with fuzz (usage: make fuzz SPEC=docs/specs/foo.tex)
	@fuzz -t "$(SPEC)" > /dev/null
	@echo "fuzz: $(SPEC) OK"

prob: ## Animate and model-check a Z spec with ProB (usage: make prob SPEC=docs/specs/foo.tex)
	@uv run python -m biff.commands.prob_gate --probcli "$(PROBCLI)" --spec "$(SPEC)" \
		--setsize $(PROB_SETSIZE) --maxint $(PROB_MAXINT) \
		--timeout $(PROB_TIMEOUT) --log-dir "$(PROB_LOG_DIR)" \
		$(if $(PROB_WALL_TIMEOUT),--wall-timeout "$(PROB_WALL_TIMEOUT)")
	@echo "prob: $(SPEC) OK"

prob-session: ## Validate session-model.tex (fuzz + ProB, setsize 1)
	@make fuzz SPEC=docs/specs/session-model.tex
	@make prob SPEC=docs/specs/session-model.tex PROB_SETSIZE=1
	@echo "prob-session: ALL CHECKS PASSED"

format: ## Auto-format code
	uv run ruff check --fix .
	uv run ruff format .

lock-clean: ## Regenerate uv.lock without local overrides (for CI/release)
	@if [ -f uv.toml ]; then \
	    trap 'mv uv.toml.bak uv.toml 2>/dev/null' EXIT INT TERM; \
	    mv uv.toml uv.toml.bak; \
	    uv lock --upgrade-package punt-oo-ratchet; status=$$?; \
	    mv uv.toml.bak uv.toml; \
	    trap - EXIT INT TERM; \
	    exit $$status; \
	else \
	    uv lock --upgrade-package punt-oo-ratchet; \
	fi

build: ## Build wheel and sdist
	rm -rf dist/
	uv build
	uvx twine check dist/*

install: ## Build wheel and install as CLI tool
	uv build --wheel
	uv tool install --force --find-links ../.depot dist/punt_biff-*.whl

clean: ## Remove build artifacts
	rm -rf dist/ .tmp/

DEPOT := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))../.depot

depot: build ## Build and copy wheel to local depot
	@mkdir -p $(DEPOT)
	@cp dist/*.whl $(DEPOT)/
	@echo "depot: $$(ls dist/*.whl | xargs -n1 basename) -> $(DEPOT)/"

# LaTeX intermediate files to remove after compilation
LATEX_ARTIFACTS = *.aux *.log *.out *.bbl *.bcf *.blg *.run.xml *.fls \
                  *.fdb_latexmk *.synctex.gz *.toc

TEX_FILES = prfaq.tex

prfaq: ## Compile .tex to .pdf and clean artifacts
	@for f in $(TEX_FILES); do \
	  echo "Compiling $$f ..."; \
	  dir=$$(dirname "$$f"); base=$$(basename "$$f" .tex); \
	  rm -f "$$dir/$$base.pdf"; \
	  pdflatex -interaction=nonstopmode -output-directory="$$dir" "$$f" > /dev/null 2>&1; \
	  if [ -f "$$dir/$$base.bib" ] && command -v biber > /dev/null 2>&1; then \
	    (cd "$$dir" && biber "$$base") > /dev/null 2>&1 || true; \
	    pdflatex -interaction=nonstopmode -output-directory="$$dir" "$$f" > /dev/null 2>&1; \
	  fi; \
	  pdflatex -interaction=nonstopmode -output-directory="$$dir" "$$f" > /dev/null 2>&1; \
	  if [ -f "$$dir/$$base.pdf" ]; then \
	    echo "  $$dir/$$base.pdf"; \
	  else \
	    echo "Error: $$f failed to compile" >&2; exit 1; \
	  fi; \
	done
	@rm -f $(LATEX_ARTIFACTS)

clean-tex: ## Remove all LaTeX artifacts (root + docs/)
	@rm -f $(LATEX_ARTIFACTS)
	@rm -f docs/*.aux docs/*.log docs/*.out docs/*.toc docs/*.fuzz \
	       docs/*.synctex.gz docs/*.pdf docs/*.mf docs/*.pk docs/*.tfm
