.PHONY: install install-dev test run report benchmark clean

VENV ?= .venv
PY := $(VENV)/bin/python
PIP := $(VENV)/bin/pip

$(VENV):
	python3 -m venv $(VENV)

install: $(VENV)
	$(PIP) install -r requirements.txt

install-dev: $(VENV)
	$(PIP) install -r requirements-dev.txt

test:
	$(PY) -m pytest -q

run:
	$(PY) app.py

# Build a report from the sample doc: make report COMPANY="ICICI Bank" DOC=examples/ICICI_Q2FY26.txt OUT=/tmp/icici.pdf
report:
	$(PY) generate_report.py "$(COMPANY)" "$(DOC)" "$(OUT)"

# Score the app on the four benchmark decks (live key needed): make benchmark DECKS=~/decks
benchmark:
	$(PY) benchmark/score.py --decks "$(DECKS)"

clean:
	rm -rf __pycache__ */__pycache__ .pytest_cache
