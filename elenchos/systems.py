"""Retrieval systems. Every one ranks the same chunks with the same embedding model and BM25."""
import numpy as np
from .index import rrf

K = 10


def vector(dense_row, **_):
    return [int(c) for c in np.argsort(-dense_row)[:K]]


def bm25(bm_row, **_):
    return [int(c) for c in np.argsort(-bm_row)[:K]]


def hybrid(dense_row, bm_row, **_):
    return [int(c) for c in np.argsort(-rrf(dense_row, bm_row))[:K]]


def graph(bm_row, clause_rows, plan, chunk_publisher, lam=2.0, **_):
    """Graph retrieval: each (publisher, clause) pair from the plan ranks only that publisher's passages
    (Publisher -PUBLISHED-> Article -> passages) by the clause, backed off to the whole question."""
    full = bm_row / (bm_row.max() + 1e-9)
    if not plan:
        return [int(c) for c in np.argsort(-full)[:K]]
    per = []
    for (pub, _), row in zip(plan, clause_rows):
        idx = np.flatnonzero(chunk_publisher == pub)
        s = row[idx] / (row[idx].max() + 1e-9) + lam * full[idx]
        per.append([int(c) for c in idx[np.argsort(-s)][:K]])
    out = []
    for r in range(K):
        for p in per:
            if r < len(p) and p[r] not in out:
                out.append(p[r])
    for c in np.argsort(-full)[:K]:
        if int(c) not in out:
            out.append(int(c))
    return out[:K]


def score(ranked, gold):
    top = ranked[:K]
    allg = set().union(*gold) if gold else set()
    found = [any(c in g for c in top) for g in gold]
    rr = next((1 / (i + 1) for i, c in enumerate(top) if c in allg), 0.0)
    h, ap = 0, 0.0
    for i, c in enumerate(top, 1):
        if c in allg:
            h += 1; ap += h / i
    return {"hits@10": float(any(c in allg for c in top)), "mrr@10": rr, "map@10": ap / max(1, min(len(gold), K)),
            "evidence_recall@10": sum(found) / len(found), "all_evidence@10": float(all(found))}
