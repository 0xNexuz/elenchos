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


def graph(dense_row, bm_row, plan, chunk_article, beta=0.0, **_):
    """Graph picks the articles (publisher edges, entity support); the shared scorer orders chunks inside them."""
    base = rrf(dense_row, bm_row)
    if beta and plan["support"]:
        sup = np.zeros(int(chunk_article.max()) + 1)
        for a, w in plan["support"].items():
            sup[a] = w
        if sup.max() > 0:
            base = base * (1 + beta * sup[chunk_article] / sup.max())
    pubs = plan["publishers"]
    if not pubs:
        return [int(c) for c in np.argsort(-base)[:K]]
    per = []
    for p in pubs:
        arts = plan["pub_articles"][p]
        idx = np.flatnonzero(np.isin(chunk_article, list(arts))) if arts else np.array([], dtype=int)
        per.append([int(c) for c in idx[np.argsort(-base[idx])][:K]])
    out = []
    for r in range(K):
        for p in per:
            if r < len(p) and p[r] not in out:
                out.append(p[r])
    for c in np.argsort(-base)[:K]:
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
