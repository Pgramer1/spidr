PYTHON ?= uv run python

.PHONY: reproduce
reproduce:
	$(PYTHON) -m spidr.eval.report
	$(PYTHON) -m spidr.eval.plots
