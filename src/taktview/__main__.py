"""Run the Taktview dashboard and pipeline."""

from __future__ import annotations

import logging
import os

import uvicorn


def main() -> None:
    logging.basicConfig(
        level=os.environ.get("TAKTVIEW_LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    host = os.environ.get("TAKTVIEW_HOST", "0.0.0.0")
    port = int(os.environ.get("TAKTVIEW_PORT", "8000"))
    uvicorn.run("taktview.app:app", host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
