.PHONY: setup seed dev test lint probe fixtures spike

setup:
	uv sync

seed:
	uv run python -m docsdue_voice.backends.sandbox

dev:
	uv run uvicorn docsdue_voice.app:create_app_from_env --factory --host 127.0.0.1 --port 8765

test:
	uv run pytest

lint:
	uv run ruff check .
	uv run ruff format --check .

probe:
	uv run python scripts/sdk_probe.py --write

fixtures:
	./scripts/make_fixtures.sh

spike:
	RUN_LIVE=1 uv run python scripts/spike_live.py
	RUN_LIVE=1 uv run python scripts/spike_read.py
