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
	@echo "Demo becomes available after R5 (Inspector). Current package: R1."

replay:
	@test -n "$(RUN)" || (echo "Usage: make replay RUN=<run_id>" && exit 1)
	$(UV) run --python $(PYTHON) relay replay $(RUN)

report:
	@echo "Report becomes available after R6 (Provider and experiments)."
