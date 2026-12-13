"""MultiHop-RAG loading, chunking, gold evidence mapping and the frozen split."""
import collections, glob, hashlib, json, os, re

HELD_OUT_MODULUS = 5  # sha256(query) % 5 == 0 -> held-out test; fixed in the first commit, before any tuning


def norm(s):
    return re.sub(r"\s+", " ", s).strip().lower()


def load():
    d = os.environ.get("ELENCHOS_DATA")
    if not d:
        from huggingface_hub import snapshot_download
        d = snapshot_download("yixuantt/MultiHopRAG", repo_type="dataset")
    files = glob.glob(os.path.join(d, "**", "*.json"), recursive=True)
    corpus = json.load(open(next(f for f in files if "corpus" in os.path.basename(f).lower())))
    queries = json.load(open(next(f for f in files if "multihoprag" in os.path.basename(f).lower())))
    limit = int(os.environ.get("ELENCHOS_LIMIT_ARTICLES", "0"))
    if limit:
        corpus = corpus[:limit]
    return corpus, queries


def is_held_out(q):
    return int(hashlib.sha256(q["query"].encode()).hexdigest(), 16) % HELD_OUT_MODULUS == 0


def split(queries, name):
    """name: 'tune' or 'test'. Null queries stay in (they matter for answering, not for retrieval metrics)."""
    return [q for q in queries if is_held_out(q) == (name == "test")]


def split_fingerprint(queries):
    ids = sorted(hashlib.sha256(q["query"].encode()).hexdigest() for q in queries if is_held_out(q))
    return hashlib.sha256("\n".join(ids).encode()).hexdigest()


def chunk(corpus, words=180):
    """Sentence-packed chunks of ~180 words. Both systems rank exactly these chunks."""
    chunks = []
    for ai, a in enumerate(corpus):
        body = norm(a["body"])
        start, cur, n, pos = 0, [], 0, 0
        for s in re.split(r"(?<=[.!?]) ", body):
            cur.append(s); n += len(s.split()); pos += len(s) + 1
            if n >= words:
                chunks.append({"a": ai, "s": start, "e": pos, "text": " ".join(cur)}); start, cur, n = pos, [], 0
        if cur:
            chunks.append({"a": ai, "s": start, "e": pos, "text": " ".join(cur)})
    return chunks


class Gold:
    def __init__(self, corpus, chunks):
        self.corpus, self.chunks = corpus, chunks
        self.by_article = collections.defaultdict(list)
        for i, c in enumerate(chunks):
            self.by_article[c["a"]].append(i)
        self.title = {norm(a["title"]): i for i, a in enumerate(corpus)}
        self.url = {a["url"]: i for i, a in enumerate(corpus)}

    def for_query(self, q):
        """One set of gold chunk ids per evidence fact."""
        out = []
        for ev in q.get("evidence_list", []):
            ai = self.url.get(ev.get("url"))
            if ai is None:
                ai = self.title.get(norm(ev.get("title", "")))
            if ai is None:
                out.append(set()); continue
            body, fact = norm(self.corpus[ai]["body"]), norm(ev["fact"])
            ids = self.by_article[ai]
            p = body.find(fact)
            if p >= 0:
                g = {c for c in ids if self.chunks[c]["s"] < p + len(fact) and self.chunks[c]["e"] > p}
            else:
                ft = set(fact.split())
                g = {max(ids, key=lambda c: len(ft & set(self.chunks[c]["text"].split())))}
            out.append(g)
        return out


def chunk_with_metadata(corpus, c):
    a = corpus[c["a"]]
    return f"Source: {a['source']}. Title: {a['title']}. Published: {a.get('published_at', '')}. {c['text']}"
