.PHONY: demo test replay install clean

PYTHON ?= python3

install:
	$(PYTHON) -m pip install -r requirements.txt || true

demo:
	$(PYTHON) run.py --replay

replay:
	$(PYTHON) run.py --replay

live:
	$(PYTHON) run.py --live

test:
	$(PYTHON) -m unittest discover -s tests -v

clean:
	rm -rf traces/*.jsonl traces/test_runs __pycache__ src/__pycache__ src/*/__pycache__ tests/__pycache__ STOP TEST_STOP
