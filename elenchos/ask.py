"""Ask one question against the live graph in HydraDB: python -m elenchos.ask "question". Prints the answer, its path and its sources."""
import sys
import numpy as np
from . import data, systems
from .index import BM25
from .graph import GraphIndex
from .ingest import open_graph, ingest


def main():
    q = " ".join(sys.argv[1:]).strip()
    if not q:
        raise SystemExit('usage: python -m elenchos.ask "your question"')
    corpus, _ = data.load(); chunks = data.chunk(corpus)
    bm = BM25([data.chunk_with_metadata(corpus, c) for c in chunks])
    g = open_graph()
    try:
        ingest(g, corpus, log=lambda *a, **k: None)
        gi = GraphIndex(g, corpus, chunks)
    finally:
        g.close()
    plan = gi.plan(q)
    rows = bm.scores([q] + [st["clause"] for st in plan])
    ranked = systems.graph(rows[0], rows[1:], plan, np.array([c["a"] for c in chunks]))
    ctx = [{"source": corpus[chunks[c]["a"]]["source"], "title": corpus[chunks[c]["a"]]["title"], "published_at": corpus[chunks[c]["a"]].get("published_at", ""),
            "url": corpus[chunks[c]["a"]]["url"], "text": chunks[c]["text"]} for c in ranked]
    print("PATH")
    for st in plan:
        when = f" published {', '.join(st['date'])}" if st["date"] else ""
        print(f"  ({st['publisher']}) -[PUBLISHED]-> {len(st['articles'])} articles{when} -> passages matching: {st['clause'].strip()[:100]}")
    if not plan:
        print("  no publisher named; ranked over all articles")
    for b in gi.bridges(ranked):
        print(f"  shared entity across retrieved articles: {b['name']} ({b['type']})")
    import os
    if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("OPENROUTER_API_KEY"):
        from .answer import call, prompt, SYSTEM
        r = call([{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt({"query": q, "contexts": {"graph": ctx}}, "graph")}])
        print("\nANSWER\n  " + (r["text"] or f"(no answer: {r.get('error')})"), f"\n  cost ${r['cost_usd']:.5f}, {r['seconds']:.1f}s")
    else:
        print("\nANSWER\n  (set ANTHROPIC_API_KEY to generate an answer; sources below)")
    print("\nSOURCES")
    for i, c in enumerate(ctx, 1):
        print(f"  [{i}] {c['source']} | {c['title']} | {c['published_at'][:10]} | {c['url']}")


if __name__ == "__main__":
    main()
