# Benchmark harness

Everything needed to rerun the numbers in the top-level README.

## One command

```bash
ANTHROPIC_API_KEY=... benchmark/run.sh
```

It installs dependencies, starts a single HydraDB node in Docker, runs `make eval`, then runs `benchmark/check.py`, which compares your rerun with `benchmark/reported.json` and exits non-zero on a mismatch. Without a key, `make retrieval` reruns the retrieval numbers only.

Needs Docker and Python 3.11. A cold run takes over an hour (46 minutes of ingest into HydraDB, about 12 minutes embedding passages for the vector baseline). The answer stage costs about $0.90 and stops itself at $2 (`ELENCHOS_SPEND_CAP_USD`).

## What runs, in order

| Step | Code | What it does |
|---|---|---|
| Data | `elenchos/data.py` | Downloads MultiHop-RAG, cuts 609 articles into 5,727 passages, applies the frozen split |
| Ingest | `elenchos/ingest.py` | `SelfGraph.insert.text` per article (spaCy tier), then `insert.facts` for publisher, date and mention edges, into HydraDB |
| Tune | `elenchos/evalrun.py` | Picks `lam` from {0, 1, 2, 4} on the 2,045 tuning questions |
| Retrieval | `elenchos/evalrun.py` | Five systems on the 511 held-out questions; writes `results/retrieval.json` and the exact passages each system retrieved |
| Answers | `elenchos/answer.py` | Same model and prompt over those passages for vector RAG, BM25 and the graph system; writes accuracy, cost and latency to `results/answers.json` |
| Check | `benchmark/check.py` | Retrieval must match `reported.json` exactly; answer accuracy within 3 points (the model takes no temperature setting) |

## Extra baselines

`make baselines` sends hybrid (vector + BM25) and vector RAG with the same publisher and date filter through the same answer stage and writes `results_extra/`. It re-derives retrieval first; the CI workflow fails if that differs from `results/retrieval.json`. Output of the run we report is in `results/answers_extra.json`.

## The split

MultiHop-RAG ships no official test split. A question is held out when `sha256(question) % 5 == 0`: 511 of 2,556. The rule was committed before any tuning, `tests/test_pipeline.py` pins it, and every run prints the fingerprint of the held-out set (`6cd528478a0cb3c6…`), which `check.py` compares.

## Fairness

- Every system ranks the same passages and hands the LLM its top ten.
- One model (`claude-haiku-5-5`), one prompt, one scorer (`elenchos/answer.py`) for all systems.
- The only tuned parameter is `lam`, tuned on the tuning split inside the same command.
- Failed or blank LLM calls are counted, and the answer stage refuses to write results if more than 2% of calls fail.

## Other files

- `reported.json`: the numbers the README reports, taken from `results/`.
- `early_gate_multihop.py`: the first feasibility check, run on tuning questions before the pipeline existed. Kept for the record; it is not part of `make eval`.
