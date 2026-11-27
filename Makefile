.PHONY: demo test replay live score install trap-pack clean

PYTHON ?= python3

install:
	$(PYTHON) -m pip install -r requirements.txt
	$(PYTHON) -m playwright install chromium

demo:
	$(PYTHON) run.py --live

replay:
	$(PYTHON) run.py --replay

live:
	$(PYTHON) run.py --live

score:
	$(PYTHON) -m src.scorer.scorecard reconciliation.csv fixtures/truth.json

trap-pack:
	$(PYTHON) tests/trap-pack/run_trap_pack.py

test:
	$(PYTHON) -m unittest discover -s tests -v

clean:
	rm -rf traces/*.jsonl traces/test_runs __pycache__ src/__pycache__ src/*/__pycache__ tests/__pycache__ STOP TEST_STOP
