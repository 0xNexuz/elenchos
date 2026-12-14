"""Graph traversal over what SelfGraph wrote to HydraDB."""
import collections, datetime, re, time

from .ingest import article_id, publisher_id, slug


MONTHS = {m: i + 1 for i, m in enumerate("january february march april may june july august september october november december".split())}
DATE = re.compile(r"\b(" + "|".join(MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", re.I)
NOISE = re.compile(r"^(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?(?: \d{1,2})?(?:,? \d{4})?|(?:mon|tues|wednes|thurs|fri|satur|sun)day|\d[\d,. ]*|one|two|three|four|five|six|seven|eight|nine|ten|first|second|third|today|yesterday|analysts?|sources?|shares|officials?|the company|people)$", re.I)
BRIDGE_TYPES = ("Person", "Organization", "Product", "Work", "Event", "Place", "Facility", "Law", "Group")


class GraphIndex:
    """The Publisher -PUBLISHED-> Article -MENTIONS-> Entity edges, read out of HydraDB through SelfGraph at startup.

    The evaluation asks thousands of questions, so the edges are read once and reused rather than re-read per question.
    """

    def __init__(self, graph, corpus, chunks, log=print, mentions=True):
        t0 = time.time()
        self.corpus, self.chunks = corpus, chunks
        self.pub_articles = collections.defaultdict(set)
        self.article_date = {}
        self.art_entities = collections.defaultdict(set)
        self.entity = {}
        # Typed neighbour reads: one per publisher and one per article (about 0.1 s each on the full graph).
        # SelfGraph's export_facts returns the same edges but took 44 minutes on HydraDB at this size.
        self.load_mode = "neighbors"
        for p in sorted({a["source"] for a in corpus}):
            for n in graph.neighbors(publisher_id(p), depth=1, direction="out", types=["PUBLISHED"], limit=1000).neighbors:
                self._edge(publisher_id(p), "PUBLISHED", n.entity.id)
                m = re.fullmatch(r"article:a(\d+)", n.entity.id)
                when = str((getattr(n.entity, "properties", None) or {}).get("published_at") or "")[:10]
                if m and when:
                    self.article_date[int(m.group(1))] = when
        self.chunk_entities = collections.defaultdict(set)
        self.article_chunks = collections.defaultdict(list)
        for ci, c in enumerate(chunks):
            self.article_chunks[c["a"]].append(ci)
        if mentions:
            self.ensure_mentions(graph, sorted({i for arts in self.pub_articles.values() for i in arts}))
        self.publisher_of_slug = {slug(a["source"]): a["source"] for a in corpus}
        self.publishers = sorted({a["source"] for a in corpus}, key=len, reverse=True)
        self.stats = {"load_mode": self.load_mode, "load_seconds": round(time.time() - t0, 1), "publishers": len(self.pub_articles),
                      "articles_with_entities": len(self.art_entities), "entities": len(self.entity),
                      "published_edges": sum(len(v) for v in self.pub_articles.values()), "articles_with_date": len(self.article_date), "mention_edges": sum(len(v) for v in self.art_entities.values())}

    def ensure_mentions(self, graph, article_ids):
        """Read Article -MENTIONS-> Entity from HydraDB for these articles (once each) and mark which passages name them."""
        for i in article_ids:
            if i in self.art_entities:
                continue
            self.art_entities[i] = set()
            for n in graph.neighbors(article_id(i), depth=1, direction="out", types=["MENTIONS"], limit=1000).neighbors:
                info = {"name": n.entity.name, "type": n.entity.type, "aliases": list(n.entity.aliases)}
                self.entity[n.entity.id] = info
                self.art_entities[i].add(n.entity.id)
                names = [x.lower() for x in [info["name"], *info["aliases"]] if len(x) > 2]
                for ci in self.article_chunks[i]:
                    if any(x in self.chunks[ci]["text"] for x in names):
                        self.chunk_entities[ci].add(n.entity.id)

    types, min_shared = BRIDGE_TYPES, 2  # a small case file overrides both
    ENTITY_PREFIXES = ("person", "organization", "product", "place", "work", "group", "event", "facility", "law", "thing")

    def resolve(self, graph, name):
        """Find what SelfGraph stored for a name. Returns (entity ids, display name, type, article ids) or None.

        Ids are 'type:slug'. Extraction often files one name under several types ("Bankman-Fried" as a person and
        as an organisation) and files the possessive separately, so every type is read and the article sets are
        merged; the type with the most MENTIONS edges names the result."""
        best, ids, arts_all = None, set(), set()
        for prefix in self.ENTITY_PREFIXES:
            for sl in (slug(name), slug(name) + "-s"):
                eid = f"{prefix}:{sl}"
                try:
                    r = graph.neighbors(eid, depth=1, direction="in", types=["MENTIONS"], limit=1000)
                except Exception:
                    continue
                arts = set()
                for n in r.neighbors:
                    m = re.fullmatch(r"article:a(\d+)", n.entity.id)
                    if m and int(m.group(1)) < len(self.corpus):
                        arts.add(int(m.group(1)))
                if not arts:
                    continue
                ids.add(eid); arts_all |= arts
                if not sl.endswith("-s") and (best is None or len(arts) > best[2]):
                    best = (r.start.name, r.start.type, len(arts))
        if not arts_all:
            return None
        shown = best or (name, "Thing", 0)
        return (ids, shown[0], shown[1], arts_all)

    def co_mentioned(self, graph, articles, exclude=(), cap=25, top=12, types=None):
        """Entities that share articles with these ones: Article -MENTIONS-> Entity, read live for up to `cap` articles."""
        sample = sorted(articles, key=lambda a: self.article_date.get(a, ""))[:cap]
        self.ensure_mentions(graph, sample)
        seen, label = collections.defaultdict(set), {}
        for a in sample:
            for e in self.art_entities.get(a, ()):
                info = self.entity[e]
                if e in exclude or info["type"] not in (types or self.types):
                    continue
                name = re.sub(r"['’]s$", "", info["name"].strip(" .,'’\""))
                key = name.lower()
                if len(key) > 3 and not NOISE.match(key):
                    seen[key].add(a); label.setdefault(key, (name, info["type"]))
        for k in sorted(seen, key=len):  # fold "Ellison" into "Caroline Ellison" when only one longer name fits
            toks = k.split()
            longer = [o for o in seen if o != k and len(o.split()) > len(toks) and (o.split()[-len(toks):] == toks or o.split()[:len(toks)] == toks)]
            if len(longer) == 1:
                seen[longer[0]] |= seen.pop(k)
        keys = sorted((k for k, v in seen.items() if len(v) >= self.min_shared), key=lambda k: (-len(seen[k]), k))[:top]
        return [{"name": label[k][0], "type": label[k][1], "articles": sorted(seen[k])} for k in keys], len(sample)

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
        """Turn the question into graph hops: one (publisher, clause, articles) step per publisher it names.

        The clause runs from that publisher's mention to the next one. The articles are that publisher's PUBLISHED
        neighbours in HydraDB, narrowed to the publication date when the clause states one (Article.published_at).
        """
        mask, ms = list(query.lower()), []
        for p in self.publishers:
            pl, st = p.lower(), 0
            while True:
                j = "".join(mask).find(pl, st)
                if j < 0:
                    break
                ms.append((j, j + len(pl), p)); mask[j:j + len(pl)] = " " * len(pl); st = j + len(pl)
        ms.sort()
        steps = []
        for k, (s, e, p) in enumerate(ms):
            arts = self.articles_of(p)
            if not arts:
                continue
            clause = query[(0 if k == 0 else s):(len(query) if k == len(ms) - 1 else ms[k + 1][0])]
            days = {f"{int(y):04d}-{MONTHS[m.lower()]:02d}-{int(d):02d}" for m, d, y in DATE.findall(clause)}
            dated = {a for a in arts if self.article_date.get(a) in days} if days else set()
            steps.append({"publisher": p, "clause": clause, "articles": dated or arts, "date": sorted(days) if dated else []})
        return steps

    def bridges(self, chunk_ids, top=5):
        """Entities named in retrieved passages from two or more different articles: how the evidence connects."""
        arts, label = collections.defaultdict(set), {}
        for c in chunk_ids:
            for e in self.chunk_entities[c]:
                info = self.entity[e]
                if info["type"] not in self.types:
                    continue
                name = re.sub(r"['’]s$", "", info["name"].strip(" .,'’\""))
                key = name.lower()
                if len(key) > 3 and not NOISE.match(key):
                    arts[key].add(self.chunks[c]["a"]); label.setdefault(key, (name, info["type"]))
        keys = sorted((k for k, a in arts.items() if len(a) >= 2), key=lambda k: (-len(arts[k]), k))
        keys = [k for k in keys if not any(k != o and k in o and arts[k] <= arts[o] for o in keys)]  # "altman" under "sam altman"
        return [{"name": label[k][0], "type": label[k][1], "articles": sorted(arts[k])} for k in keys[:top]]
