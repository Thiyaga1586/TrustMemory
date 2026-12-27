"""Run the complete benchmark using ``python -m backend.app.evaluation``."""

import argparse
from pathlib import Path

from .service import execute_benchmark, root_directory, run_id_for


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=root_directory())
    parser.add_argument("--idempotency-key")
    args = parser.parse_args()
    run_id = run_id_for(args.idempotency_key)
    execute_benchmark(args.output, run_id)
    print(args.output / run_id / "report.md")


if __name__ == "__main__":
    main()
