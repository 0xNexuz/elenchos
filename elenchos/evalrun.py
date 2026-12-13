"""make eval: ingest -> tune on the tuning split -> report once on the held-out split. Every number is recomputed."""
import argparse, collections, json, os, time
import numpy as np
from . import data, systems
from .index import Embedder, HashEmbedder, BM25
from .graph import open_graph, ingest, GraphRetriever

BETAS = [0.0, 0.25, 0.5, 1.0]


def mean_rows(rows):
    return {k: round(float(np.mean([r[k] for r in rows])), 4) for k in rows[0]} | {"n": len(rows)}


def run(split_name, corpus, queries, chunks, emb, bm_plain, bm_meta, E_plain, E_meta, retriever, beta):
    Q = data.split(queries, split_name)  # null queries are ranked too (the answer stage needs them) but not scored here
    gold_of = data.Gold(corpus, chunks)
    qt = [q["query"] for q in Q]
    Eq = emb.encode_queries(qt)
    Dp, Dm = Eq @ E_plain.T, Eq @ E_meta.T
    Bp, Bm = bm_plain.scores(qt), bm_meta.scores(qt)
    chunk_article = np.array([c["a"] for c in chunks])
    plans, lat = [], []
    for q in qt:
        t = time.perf_counter(); plans.append(retriever.plan(q)); lat.append(time.perf_counter() - t)
    betas = BETAS if beta is None else [beta]
    sysf = collections.OrderedDict()
    sysf["bm25"] = lambda i: systems.bm25(Bp[i])
    sysf["vector_rag_plain"] = lambda i: systems.vector(Dp[i])
    sysf["vector_rag"] = lambda i: systems.vector(Dm[i])
    sysf["hybrid_rag"] = lambda i: systems.hybrid(Dm[i], Bm[i])
    for b in betas:
        sysf[f"graph(beta={b})"] = (lambda b: lambda i: systems.graph(Dm[i], Bm[i], plans[i], chunk_article, beta=b))(b)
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
    extra = {"graph_plan_latency_ms_mean": round(1000 * float(np.mean(lat)), 2), "graph_plan_latency_ms_p95": round(1000 * float(np.percentile(lat, 95)), 2),
             "store_calls": retriever.calls, "queries_naming_a_publisher": sum(1 for p in plans if p["publishers"]),
             "queries_with_entity_support": sum(1 for p in plans if p["support"])}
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
    plain = [c["text"] for c in chunks]; meta = [data.chunk_with_metadata(corpus, c) for c in chunks]
    E_plain, E_meta = emb.encode(plain, "plain"), emb.encode(meta, "meta")
    bm_plain, bm_meta = BM25(plain), BM25(meta)
    print(f"index ready in {time.time() - t0:.0f}s")
    graph = open_graph()
    try:
        stats, tiers = ingest(graph, corpus)
        print("ingest:", stats, "tiers:", tiers)
        retriever = GraphRetriever(graph, corpus, chunks)
        args = (corpus, queries, chunks, emb, bm_plain, bm_meta, E_plain, E_meta, retriever)
        tune, tune_extra, _ = run("tune", *args, beta=None)
        best = max(BETAS, key=lambda b: (tune[f"graph(beta={b})"]["all"]["all_evidence@10"], tune[f"graph(beta={b})"]["all"]["map@10"]))
        print("tuning split:"); table(tune)
        print(f"chosen beta on tuning split: {best}")
        test, test_extra, detail = run("test", *args, beta=best)
        test["graph"] = test.pop(f"graph(beta={best})")
        detail["ranked"]["graph"] = detail["ranked"].pop(f"graph(beta={best})")
        print("held-out split:"); table(test)
    finally:
        graph.close()
    os.makedirs(a.out, exist_ok=True)
    out = {"benchmark": "MultiHop-RAG", "held_out_rule": f"sha256(query) % {data.HELD_OUT_MODULUS} == 0", "held_out_fingerprint": data.split_fingerprint(queries),
           "articles": len(corpus), "chunks": len(chunks), "ingest": stats, "selfgraph_tiers": tiers, "chosen_beta": best,
           "tune": tune, "tune_extra": tune_extra, "test": test, "test_extra": test_extra, "seconds": round(time.time() - t0)}
    json.dump(out, open(os.path.join(a.out, "retrieval.json"), "w"), indent=1)
    ctx = [{"query": q["query"], "answer": q["answer"], "question_type": q["question_type"],
            "publishers": detail["plans"][i]["publishers"],
            "entity_paths": {str(k): v[:5] for k, v in list(detail["plans"][i]["paths"].items())[:10]},
            "contexts": {name: [{"chunk": c, "article": chunks[c]["a"], "source": corpus[chunks[c]["a"]]["source"], "title": corpus[chunks[c]["a"]]["title"],
                                 "published_at": corpus[chunks[c]["a"]].get("published_at", ""), "url": corpus[chunks[c]["a"]]["url"], "text": chunks[c]["text"]}
                                for c in detail["ranked"][name][i]] for name in ("vector_rag", "graph")}}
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
