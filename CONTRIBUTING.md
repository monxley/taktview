# Contributing

Thanks for helping with Taktview.

## Setup

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
```

Run the demo without Docker:

```bash
TAKTVIEW_CONFIG=config.example.yaml python -m taktview
```

Open http://127.0.0.1:8080.

## Checks

Before opening a pull request:

```bash
ruff check src tests
ruff format --check src tests
mypy src/taktview
pytest
```

## Rules that are not negotiable

- Keep the project Apache-2.0.
- Do not add `ultralytics` or YOLO weights (AGPL-3.0).
- Do not bundle RF-DETR Atto/Femto/Pico/XL/2XL (PML 1.0).
- Do not add face recognition or default video recording.
- Do not commit camera passwords, bot tokens, or production footage.

## Pull requests

Describe the shopfloor problem, the change, and the tests you ran. If you add a detector layout, include a unit test with synthetic tensors. Do not invent FPS or accuracy numbers.
