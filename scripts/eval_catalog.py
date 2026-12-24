#!/usr/bin/env python3
"""Evaluate object-catalog cycle labels. Offline synthetic mode needs no weights."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from taktview.part_catalog.eval import (  # noqa: E402
    build_synthetic_cycles,
    evaluate_rows,
    load_manifest,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Compute precision, recall, F1, and count MAE for labeled catalog cycles. "
            "Use --synthetic for a deterministic offline fixture."
        )
    )
    parser.add_argument("--manifest", type=Path, help="JSONL file of labeled cycles")
    parser.add_argument(
        "--synthetic",
        action="store_true",
        help="run a deterministic vector fixture instead of a manifest",
    )
    parser.add_argument("--cycles", type=int, default=25, help="synthetic cycle count")
    parser.add_argument("--seed", type=int, default=7, help="synthetic RNG seed")
    parser.add_argument("--threshold", type=float, default=0.80, help="cosine match threshold")
    parser.add_argument(
        "--duplicate-window-s",
        type=float,
        default=1.5,
        help="seconds to suppress a repeated SKU match",
    )
    parser.add_argument("--json", action="store_true", help="print metrics as JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.synthetic:
        rows = build_synthetic_cycles(cycles=args.cycles, seed=args.seed)
    elif args.manifest is not None:
        rows = load_manifest(args.manifest)
    else:
        print("provide --manifest PATH or --synthetic", file=sys.stderr)
        return 2
    report = evaluate_rows(
        rows,
        threshold=args.threshold,
        duplicate_window_s=args.duplicate_window_s,
    )
    if args.json:
        print(json.dumps(report, sort_keys=True))
    else:
        print(f"cycles: {report['cycles']}")
        print(f"precision: {report['precision']:.4f}")
        print(f"recall: {report['recall']:.4f}")
        print(f"f1: {report['f1']:.4f}")
        print(f"count_mae: {report['count_mae']:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
