"""make eval: ingest -> tune on the tuning split -> report once on the held-out split. Every number is recomputed."""
import argparse, collections, json, os, time
import numpy as np
from . import data, systems
from .index import Embedder, HashEmbedder, BM25
from .graph import GraphIndex
from .ingest import open_graph, ingest

LAMS = [0.0, 1.0, 2.0, 4.0]  # weight of the whole question next to the publisher's clause; chosen on the tuning split


def mean_rows(rows):
    return {k: round(float(np.mean([r[k] for r in rows])), 4) for k in rows[0]} | {"n": len(rows)}


def run(split_name, corpus, queries, chunks, emb, bm_meta, E_meta, gi, lam):
    Q = data.split(queries, split_name)  # null queries are ranked too (the answer stage needs them) but not scored here
    gold_of = data.Gold(corpus, chunks)
    qt = [q["query"] for q in Q]
    Eq = emb.encode_queries(qt); embed_s = emb.seconds_per_query(qt)
    Dm = Eq @ E_meta.T
    t = time.perf_counter(); Bm = bm_meta.scores(qt); bm_s = (time.perf_counter() - t) / len(qt)
    chunk_article = np.array([c["a"] for c in chunks])
    t = time.perf_counter()
    plans = [gi.plan(q) for q in qt]
    flat = [st["clause"] for pl in plans for st in pl]
    C = bm_meta.scores(flat) if flat else np.zeros((0, len(chunks)))
    offs = np.cumsum([0] + [len(pl) for pl in plans])
    plan_s = (time.perf_counter() - t) / len(qt)
    lams = LAMS if lam is None else [lam]
    sysf = collections.OrderedDict()
    sysf["vector_rag"] = lambda i: systems.vector(Dm[i])
    sysf["bm25"] = lambda i: systems.bm25(Bm[i])
    sysf["hybrid_rag"] = lambda i: systems.hybrid(Dm[i], Bm[i])
    # A vector index given the same publisher and date edges as a metadata filter (no clause split): how much of the
    # gain a filter alone buys the baseline.
    sysf["vector_rag+publisher_filter"] = lambda i: systems.graph(Dm[i], [Dm[i]] * len(plans[i]), plans[i], chunk_article, lam=0.0)
    for l in lams:
        sysf[f"graph(lam={l})"] = (lambda l: lambda i: systems.graph(Bm[i], C[offs[i]:offs[i + 1]], plans[i], chunk_article, lam=l))(l)
    res, ranked = {}, {}
    for name, f in sysf.items():
        rows = collections.defaultdict(list); ranked[name] = []
        for i, q in enumerate(Q):
            r = f(i); ranked[name].append(r)
            if q["question_type"] == "null_query":
                continue
            m = systems.score(r, gold_of.for_query(q))
            rows["all"].append(m); rows[q["question_type"]].append(m)
        res[name] = {g: mean_rows(v) for g, v in rows.items()}
    extra = {"retrieval_latency_ms_per_question": {"vector_rag": round(1000 * embed_s, 2), "bm25": round(1000 * bm_s, 2), "graph": round(1000 * (bm_s + plan_s), 2)},
             "questions_naming_a_publisher": sum(1 for p in plans if p), "questions_with_a_date_hop": sum(1 for p in plans if any(st["date"] for st in p)), "questions": len(Q)}
    return res, extra, {"queries": Q, "ranked": ranked, "plans": plans}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test-embedder", action="store_true", help="hash embedder, unit tests only")
    ap.add_argument("--out", default="results")
    a = ap.parse_args()
    t0 = time.time()
    corpus, queries = data.load()
    chunks = data.chunk(corpus)
    print(f"{len(corpus)} articles, {len(chunks)} chunks, {len(queries)} queries; held-out fingerprint {data.split_fingerprint(queries)[:16]}")
    emb = HashEmbedder() if a.test_embedder else Embedder()
    meta = [data.chunk_with_metadata(corpus, c) for c in chunks]
    E_meta = emb.encode(meta, "meta")
    bm_meta = BM25(meta)
    print(f"index ready in {time.time() - t0:.0f}s")
    graph = open_graph()
    try:
        stats, tiers = ingest(graph, corpus)
        print("ingest:", stats, "tiers:", tiers, flush=True)
        gi = GraphIndex(graph, corpus, chunks)
        print("graph read back from the store:", gi.stats)
        args = (corpus, queries, chunks, emb, bm_meta, E_meta, gi)
        tune, tune_extra, _ = run("tune", *args, lam=None)
        best = max(LAMS, key=lambda l: (tune[f"graph(lam={l})"]["all"]["all_evidence@10"], tune[f"graph(lam={l})"]["all"]["map@10"]))
        print("tuning split:"); table(tune)
        print(f"chosen lam on tuning split: {best}")
        test, test_extra, detail = run("test", *args, lam=best)
        test["graph"] = test.pop(f"graph(lam={best})")
        detail["ranked"]["graph"] = detail["ranked"].pop(f"graph(lam={best})")
        print("held-out split:"); table(test)
    finally:
        graph.close()
    os.makedirs(a.out, exist_ok=True)
    out = {"benchmark": "MultiHop-RAG", "held_out_rule": f"sha256(query) % {data.HELD_OUT_MODULUS} == 0", "held_out_fingerprint": data.split_fingerprint(queries),
           "articles": len(corpus), "chunks": len(chunks), "ingest": stats, "selfgraph_tiers": tiers, "graph": gi.stats, "chosen_lam": best,
           "tune": tune, "tune_extra": tune_extra, "test": test, "test_extra": test_extra, "seconds": round(time.time() - t0)}
    json.dump(out, open(os.path.join(a.out, "retrieval.json"), "w"), indent=1)
    CONTEXT_SYSTEMS = [n for n in os.environ.get("ELENCHOS_CONTEXT_SYSTEMS", "vector_rag,bm25,graph").split(",") if n in detail["ranked"]]
    ctx = [{"query": q["query"], "answer": q["answer"], "question_type": q["question_type"],
            "plan": [{"publisher": st["publisher"], "clause": st["clause"], "articles": len(st["articles"]), "date": st["date"]} for st in detail["plans"][i]],
            "bridges": {name: gi.bridges(detail["ranked"][name][i]) for name in ("vector_rag", "graph")},
            "contexts": {name: [{"chunk": c, "article": chunks[c]["a"], "source": corpus[chunks[c]["a"]]["source"], "title": corpus[chunks[c]["a"]]["title"],
                                 "published_at": corpus[chunks[c]["a"]].get("published_at", ""), "url": corpus[chunks[c]["a"]]["url"], "text": chunks[c]["text"]}
                                for c in detail["ranked"][name][i]] for name in CONTEXT_SYSTEMS}}
           for i, q in enumerate(detail["queries"])]
    json.dump(ctx, open(os.path.join(a.out, "contexts_test.json"), "w"))
    print("extra:", test_extra)


def table(res):
    cols = ["hits@10", "mrr@10", "map@10", "evidence_recall@10", "all_evidence@10"]
    print("| system | " + " | ".join(cols) + " |\n|---|" + "---|" * len(cols))
    for name, r in res.items():
        print(f"| {name} | " + " | ".join(str(r["all"][c]) for c in cols) + " |")


if __name__ == "__main__":
    main()
