.PHONY: install run test demo clean

install:
	python -m pip install -e ".[test,ocr]"

run:
	uvicorn app.main:app --reload

test:
	pytest -q

demo:
	python scripts/demo_flow.py

clean:
	rm -f ct200.db
	rm -f generated_output/index.json
	rm -f generated_output/generations/*.json
