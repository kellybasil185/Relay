.PHONY: setup test lint demo replay report

PYTHON ?= 3.12
UV ?= uv

setup:
	$(UV) sync --python $(PYTHON) --extra dev

test:
	$(UV) run --python $(PYTHON) --extra dev pytest

lint:
	$(UV) run --python $(PYTHON) --extra dev ruff check src tests

demo:
	$(UV) run --python $(PYTHON) relay demo

replay:
	@test -n "$(RUN)" || (echo "Usage: make replay RUN=<run_id>" && exit 1)
	$(UV) run --python $(PYTHON) relay replay $(RUN)

report:
	$(UV) run --python $(PYTHON) relay report
