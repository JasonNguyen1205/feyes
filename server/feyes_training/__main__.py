from __future__ import annotations
import argparse
import json
from pathlib import Path
from .grouped_splits import prepare_grouped_splits


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare leakage-safe FEYES grouped split candidates")
    parser.add_argument("--images-csv", type=Path, required=True)
    parser.add_argument("--annotations-db", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=20261224)
    args = parser.parse_args()
    summary = prepare_grouped_splits(args.images_csv, args.annotations_db, args.output_dir, seed=args.seed)
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
