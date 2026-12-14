"""Compare a rerun (results/) with the numbers this repo reports (benchmark/reported.json).

Retrieval is deterministic and must match exactly. Answer accuracy comes from an LLM that takes no temperature
setting, so it may move; anything beyond 3 points is flagged. Exit code 1 on a mismatch.
"""
import json, os, sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
rep = json.load(open(os.path.join(os.path.dirname(__file__), "reported.json")))
ret = json.load(open(os.path.join(ROOT, "results", "retrieval.json")))
bad = 0


def row(name, got, want, tol):
    global bad
    ok = abs(got - want) <= tol
    bad += not ok
    print(f"{'ok  ' if ok else 'DIFF'} {name:<52} rerun {got:.4f}  reported {want:.4f}  (tolerance {tol})")


if ret["held_out_fingerprint"] != rep["split_fingerprint"]:
    bad += 1; print("DIFF held-out split fingerprint", ret["held_out_fingerprint"], "!=", rep["split_fingerprint"])
else:
    print("ok   held-out split fingerprint", rep["split_fingerprint"][:16])
for system, want in rep["all_evidence_at_10"].items():
    row(f"all evidence in top 10: {system}", ret["test"][system]["all"]["all_evidence@10"], want, 0.0005)
path = os.path.join(ROOT, "results", "answers.json")
if os.path.exists(path):
    ans = json.load(open(path))
    for system, want in rep["answer_accuracy"].items():
        row(f"answer accuracy: {system}", ans["systems"][system]["accuracy"], want, 0.03)
else:
    print("note: results/answers.json is missing, so answer accuracy was not rerun (set ANTHROPIC_API_KEY and run make eval)")
sys.exit(1 if bad else 0)
