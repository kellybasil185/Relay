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
	@echo "Replay becomes available after R3 (Runner and replay). Usage: make replay RUN=<id>"

report:
	@echo "Report becomes available after R6 (Provider and experiments)."
