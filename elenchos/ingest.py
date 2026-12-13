"""Ingest: SelfGraph turns each article into entities and relations and writes them to HydraDB.

Graph shape (all written through SelfGraph):
  (Publisher)-[PUBLISHED]->(Article)-[MENTIONS]->(entity SelfGraph extracted from the article text)
plus the relations SelfGraph extracts between the entities themselves.
"""
import os, re, time, collections


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def open_graph():
    """HydraDB over Bolt by default. ELENCHOS_STORE=kuzu is for unit tests only."""
    from selfgraph import SyncSelfGraph
    if os.environ.get("ELENCHOS_STORE") == "kuzu":
        from selfgraph import KuzuStore
        store = KuzuStore(os.environ.get("ELENCHOS_KUZU_PATH", ":memory:"))
    else:
        from selfgraph import HydraDBStore
        token = os.environ.get("HYDRADB_TOKEN") or open(os.environ.get("HYDRADB_TOKEN_FILE", ".hydradb/auth-token")).read().strip()
        store = HydraDBStore(os.environ.get("HYDRADB_URI", "bolt://127.0.0.1:7687"), auth=("neo4j", token))
    return SyncSelfGraph(store, namespace=os.environ.get("ELENCHOS_NAMESPACE", "elenchos"))


MARKER = "meta:ingest-complete"


def article_id(i):
    return f"article:a{i}"


def publisher_id(name):
    return f"publisher:{slug(name)}"


def ingest(graph, corpus, log=print):
    """Idempotent: SelfGraph skips a source whose text it already holds."""
    t0 = time.time(); stats = collections.Counter(); tiers = None
    pubs = sorted({a["source"] for a in corpus})
    try:  # a finished ingest leaves a marker linked to every publisher
        done = graph.neighbors(MARKER, depth=1, direction="out", types=["COVERS"], limit=1000)
        if done.start.name == f"ingest complete: {len(corpus)} articles" and len(done.neighbors) == len(pubs):
            log(f"graph already holds all {len(corpus)} articles; skipping ingest")
            return {"articles": 0, "already_ingested": len(corpus), "seconds": round(time.time() - t0)}, None
    except Exception:
        pass
    graph.insert.facts({"entities": [{"id": publisher_id(p), "type": "Publisher", "name": p} for p in pubs]})
    for i, a in enumerate(corpus):
        r = graph.insert.text(a["body"], source_id=f"a{i}", event_time=a.get("published_at") or None,
                              metadata={"publisher": a["source"], "title": a["title"], "url": a["url"]})
        tiers = tiers or dict(r.tiers)
        ents = [e.id for e in r.entities]
        if not ents and any("source_unchanged" in str(w) for w in r.warnings):
            stats["unchanged"] += 1
            continue
        facts = {"entities": [{"id": article_id(i), "type": "Article", "name": a["title"],
                               "properties": {"idx": i, "url": a["url"], "published_at": a.get("published_at", "")}}],
                 "relations": [{"from_entity": publisher_id(a["source"]), "type": "PUBLISHED", "to_entity": article_id(i)}] +
                              [{"from_entity": article_id(i), "type": "MENTIONS", "to_entity": e} for e in ents]}
        graph.insert.facts(facts, event_time=a.get("published_at") or None)
        stats["articles"] += 1; stats["entities_linked"] += len(ents); stats["relations_extracted"] += len(r.relations)
        if (i + 1) % 25 == 0:
            log(f"  ingested {i + 1}/{len(corpus)} articles in {time.time() - t0:.0f}s {dict(stats)}", flush=True)
    graph.insert.facts({"entities": [{"id": MARKER, "type": "Meta", "name": f"ingest complete: {len(corpus)} articles"}],
                        "relations": [{"from_entity": MARKER, "type": "COVERS", "to_entity": publisher_id(p)} for p in pubs]})
    stats["seconds"] = round(time.time() - t0)
    return dict(stats), tiers


if __name__ == "__main__":
    from . import data
    corpus, _ = data.load()
    g = open_graph()
    try:
        print("ingest:", ingest(g, corpus))
    finally:
        g.close()


