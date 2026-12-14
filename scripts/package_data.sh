#!/usr/bin/env bash
# Developer helper: turn the cached HydraDB store and the corpus into the two archives the Docker image downloads.
set -euo pipefail
mkdir -p /tmp/pkg /tmp/appdata
sudo tar -czf /tmp/pkg/store.tar.gz -C .hydradb store
pip install -q huggingface_hub
python - <<'PY'
import json, glob, os, sys
sys.path.insert(0, ".")
from elenchos import data
corpus, queries = data.load()
json.dump(corpus, open("/tmp/appdata/corpus.json", "w"))
# Example questions for the page come from the tuning split only.
ex = [q for q in queries if not data.is_held_out(q) and q["question_type"] != "null_query"]
json.dump(ex[:400], open("/tmp/appdata/MultiHopRAG.json", "w"))
PY
tar -czf /tmp/pkg/appdata.tar.gz -C /tmp/appdata .
ls -la /tmp/pkg
