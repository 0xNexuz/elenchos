"""Graph traversal over what SelfGraph wrote to HydraDB."""
import collections, re, time

from .ingest import article_id, publisher_id, slug


BRIDGE_TYPES = ("Person", "Organization", "Product", "Work", "Event", "Place", "Facility", "Law", "Group")


class GraphIndex:
    """The Publisher -PUBLISHED-> Article -MENTIONS-> Entity edges, read out of HydraDB through SelfGraph at startup.

    The evaluation asks thousands of questions, so the edges are read once and reused rather than re-read per question.
    """

    def __init__(self, graph, corpus, chunks, log=print):
        t0 = time.time()
        self.corpus, self.chunks = corpus, chunks
        self.pub_articles = collections.defaultdict(set)
        self.art_entities = collections.defaultdict(set)
        self.entity = {}
        # Typed neighbour reads: one per publisher and one per article (about 0.1 s each on the full graph).
        # SelfGraph's export_facts returns the same edges but took 44 minutes on HydraDB at this size.
        self.load_mode = "neighbors"
        for p in sorted({a["source"] for a in corpus}):
            for n in graph.neighbors(publisher_id(p), depth=1, direction="out", types=["PUBLISHED"], limit=1000).neighbors:
                self._edge(publisher_id(p), "PUBLISHED", n.entity.id)
        for i in sorted({i for arts in self.pub_articles.values() for i in arts}):
            for n in graph.neighbors(article_id(i), depth=1, direction="out", types=["MENTIONS"], limit=1000).neighbors:
                self.entity[n.entity.id] = {"name": n.entity.name, "type": n.entity.type, "aliases": list(n.entity.aliases)}
                self._edge(article_id(i), "MENTIONS", n.entity.id)
        self.publisher_of_slug = {slug(a["source"]): a["source"] for a in corpus}
        self.publishers = sorted({a["source"] for a in corpus}, key=len, reverse=True)
        self.ent_articles = collections.defaultdict(set)
        for a, es in self.art_entities.items():
            for e in es:
                self.ent_articles[e].add(a)
        # chunk-level mentions: which of the article's SelfGraph entities are named in this chunk
        self.chunk_entities = []
        for c in chunks:
            found = set()
            for e in self.art_entities.get(c["a"], ()):
                info = self.entity.get(e)
                if info and any(len(n) > 2 and n.lower() in c["text"] for n in [info["name"], *info["aliases"]]):
                    found.add(e)
            self.chunk_entities.append(found)
        self.stats = {"load_mode": self.load_mode, "load_seconds": round(time.time() - t0, 1), "publishers": len(self.pub_articles),
                      "articles_with_entities": len(self.art_entities), "entities": len(self.ent_articles),
                      "published_edges": sum(len(v) for v in self.pub_articles.values()), "mention_edges": sum(len(v) for v in self.art_entities.values())}

    def _edge(self, f, t, to):
        if t == "PUBLISHED":
            m = re.fullmatch(r"article:a(\d+)", to)
            if m and int(m.group(1)) < len(self.corpus):
                self.pub_articles[f].add(int(m.group(1)))
        elif t == "MENTIONS":
            m = re.fullmatch(r"article:a(\d+)", f)
            if m and int(m.group(1)) < len(self.corpus):
                self.art_entities[int(m.group(1))].add(to)

    def articles_of(self, publisher):
        return self.pub_articles.get(publisher_id(publisher), set())

    def plan(self, query):
        """Split the question at each publisher it names: [(publisher, clause)]. The clause runs from that mention to the next."""
        low, mask, ms = query.lower(), list(query.lower()), []
        for p in self.publishers:
            pl, st = p.lower(), 0
            while True:
                j = "".join(mask).find(pl, st)
                if j < 0:
                    break
                ms.append((j, j + len(pl), p)); mask[j:j + len(pl)] = " " * len(pl); st = j + len(pl)
        ms.sort()
        out = []
        for k, (s, e, p) in enumerate(ms):
            lo = 0 if k == 0 else s
            hi = len(query) if k == len(ms) - 1 else ms[k + 1][0]
            out.append((p, query[lo:hi]))
        return out

    def bridges(self, chunk_ids, top=5):
        """Entities named in retrieved passages from two or more different articles: how the evidence connects."""
        arts = collections.defaultdict(set)
        for c in chunk_ids:
            for e in self.chunk_entities[c]:
                arts[e].add(self.chunks[c]["a"])
        cand = [(len(a), -len(self.ent_articles[e]), e) for e, a in arts.items() if len(a) >= 2 and self.entity[e]["type"] in BRIDGE_TYPES and len(self.entity[e]["name"]) > 3]
        cand.sort(reverse=True)
        return [{"id": e, "name": self.entity[e]["name"], "type": self.entity[e]["type"], "articles": sorted(arts[e])} for _, _, e in cand[:top]]
