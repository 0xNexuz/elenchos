#!/usr/bin/env bash
# One entry point for the benchmark: starts HydraDB, reruns every number, then compares the rerun with the committed results.
# Usage: ANTHROPIC_API_KEY=... benchmark/run.sh        (from the repo root; needs Docker and Python 3.11)
set -euo pipefail
cd "$(dirname "$0")/.."
make install
make hydradb
make eval            # ingest -> tune on the tuning split -> held-out retrieval -> answers, cost, latency (writes results/)
python3 benchmark/check.py
