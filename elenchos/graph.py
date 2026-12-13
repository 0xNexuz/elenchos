"""The graph side. SelfGraph turns each article into entities and relations and stores them in HydraDB.

Graph shape (all written through SelfGraph):
  (Publisher)-[PUBLISHED]->(Article)-[MENTIONS]->(entity extracted from the article text)
plus whatever relations SelfGraph extracts between the entities themselves.

At query time the graph, not the vector index, decides which articles are in play:
  1. publishers named in the question -> their articles          (Publisher -PUBLISHED-> Article)
  2. entities SelfGraph seeds from the question -> articles that mention them (Entity <-MENTIONS- Article)
The shared chunk scorer then ranks passages inside those articles.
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


def article_id(i):
    return f"article:a{i}"


def publisher_id(name):
    return f"publisher:{slug(name)}"


def ingest(graph, corpus, log=print):
    """Idempotent: SelfGraph skips a source whose text it already holds."""
    t0 = time.time(); stats = collections.Counter(); tiers = None
    pubs = sorted({a["source"] for a in corpus})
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
            log(f"  ingested {i + 1}/{len(corpus)} articles in {time.time() - t0:.0f}s {dict(stats)}")
    stats["seconds"] = round(time.time() - t0)
    return dict(stats), tiers


class GraphRetriever:
    def __init__(self, graph, corpus, chunks):
        self.g, self.corpus, self.chunks = graph, corpus, chunks
        self.publishers = sorted({a["source"] for a in corpus}, key=len, reverse=True)
        self._pub_articles, self._ent_articles = {}, {}
        self.calls = 0

    def _article_idx(self, entity):
        m = re.fullmatch(r"article:a(\d+)", entity.id)
        return int(m.group(1)) if m else None

    def _neighbors(self, eid, direction, rel):
        self.calls += 1
        res = self.g.neighbors(eid, depth=1, direction=direction, types=[rel], limit=1000)
        out = set()
        for n in res.neighbors:
            i = self._article_idx(n.entity)
            if i is not None and i < len(self.corpus):
                out.add(i)
        return out

    def named_publishers(self, query):
        found, low = [], query.lower()
        for p in self.publishers:
            if p.lower() in low:
                found.append(p); low = low.replace(p.lower(), " ")
        return found

    def articles_of(self, publisher):
        if publisher not in self._pub_articles:
            self._pub_articles[publisher] = self._neighbors(publisher_id(publisher), "out", "PUBLISHED")
        return self._pub_articles[publisher]

    def articles_mentioning(self, eid):
        if eid not in self._ent_articles:
            self._ent_articles[eid] = self._neighbors(eid, "in", "MENTIONS")
        return self._ent_articles[eid]

    def plan(self, query, k_seeds=12, max_df=80):
        """Returns the named publishers, their articles, and per-article entity support with the path that earned it."""
        pubs = self.named_publishers(query)
        self.calls += 1
        hits = self.g.search(query, kinds=["entity"], k=k_seeds).hits
        support = collections.defaultdict(float); paths = collections.defaultdict(list)
        for h in hits:
            e = h.entity
            if e is None or e.type in ("Publisher", "Article"):
                continue
            arts = self.articles_mentioning(e.id)
            if not arts or len(arts) > max_df:
                continue
            w = float(h.score) / (len(arts) ** 0.5)
            for a in arts:
                support[a] += w; paths[a].append(e.name)
        return {"publishers": pubs, "pub_articles": {p: self.articles_of(p) for p in pubs}, "support": dict(support), "paths": dict(paths)}
