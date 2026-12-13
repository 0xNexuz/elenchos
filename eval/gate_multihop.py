"""Gate experiment: does structure beat a fair vector baseline on MultiHop-RAG evidence retrieval?

Tuning split only. The held-out split is defined by a hash of the query text and is never read here.
"""
import json, re, glob, hashlib, collections, os, sys, time
import numpy as np

K = 10

def norm(s):
    return re.sub(r"\s+", " ", s).strip().lower()

def load():
    from huggingface_hub import snapshot_download
    d = snapshot_download("yixuantt/MultiHopRAG", repo_type="dataset")
    files = glob.glob(os.path.join(d, "**", "*.json"), recursive=True)
    print("dataset files:", [os.path.relpath(f, d) for f in files])
    corpus = json.load(open([f for f in files if "corpus" in os.path.basename(f).lower()][0]))
    queries = json.load(open([f for f in files if "multihoprag" in os.path.basename(f).lower()][0]))
    return corpus, queries

def held_out(q):
    return int(hashlib.sha256(q["query"].encode()).hexdigest(), 16) % 5 == 0

def chunk(corpus, words=180):
    chunks = []
    for ai, a in enumerate(corpus):
        body = norm(a["body"])
        sents = re.split(r"(?<=[.!?]) ", body)
        start, cur, n = 0, [], 0
        pos = 0
        for s in sents:
            cur.append(s); n += len(s.split()); pos += len(s) + 1
            if n >= words:
                chunks.append({"a": ai, "s": start, "e": pos, "text": " ".join(cur)}); start, cur, n = pos, [], 0
        if cur:
            chunks.append({"a": ai, "s": start, "e": pos, "text": " ".join(cur)})
    return chunks

def gold_chunks(q, corpus, chunks, by_article, title_idx, url_idx):
    """One set of chunk ids per evidence fact."""
    out = []
    for ev in q["evidence_list"]:
        ai = url_idx.get(ev.get("url")) if ev.get("url") in url_idx else title_idx.get(norm(ev.get("title", "")))
        if ai is None:
            out.append(set()); continue
        body = norm(corpus[ai]["body"]); fact = norm(ev["fact"])
        p = body.find(fact)
        ids = by_article[ai]
        if p >= 0:
            g = {c for c in ids if chunks[c]["s"] < p + len(fact) and chunks[c]["e"] > p}
        else:
            ft = set(fact.split())
            best = max(ids, key=lambda c: len(ft & set(chunks[c]["text"].split())))
            g = {best}
        out.append(g)
    return out

def score(ranked, gold):
    top = ranked[:K]
    allg = set().union(*gold) if gold else set()
    hit = any(c in allg for c in top)
    found = [any(c in g for c in top) for g in gold]
    rr = next((1 / (i + 1) for i, c in enumerate(top) if c in allg), 0.0)
    h = 0; ap = 0.0
    for i, c in enumerate(top, 1):
        if c in allg: h += 1; ap += h / i
    ap /= max(1, min(len(gold), K))
    return {"hits@10": float(hit), "mrr@10": rr, "map@10": ap,
            "evidence_recall@10": sum(found) / len(found), "all_evidence@10": float(all(found))}

def bm25_matrix(texts):
    import scipy.sparse as sp
    from sklearn.feature_extraction.text import CountVectorizer
    cv = CountVectorizer(lowercase=True, token_pattern=r"(?u)\b\w+\b")
    tf = cv.fit_transform(texts).astype(np.float32).tocoo()
    N = tf.shape[0]; dl = np.asarray(tf.tocsr().sum(1)).ravel(); avg = dl.mean()
    df = np.bincount(tf.col, minlength=tf.shape[1])
    idf = np.log(1 + (N - df + 0.5) / (df + 0.5))
    w = idf[tf.col] * tf.data * 2.2 / (tf.data + 1.2 * (0.25 + 0.75 * dl[tf.row] / avg))
    M = sp.csr_matrix((w, (tf.row, tf.col)), shape=tf.shape).T.tocsr()
    def f(qs):
        Q = cv.transform(qs); Q.data[:] = 1.0
        return (Q @ M).toarray()
    return f

def rrf(*score_rows, k=60):
    out = np.zeros_like(score_rows[0], dtype=np.float64)
    for s in score_rows:
        r = np.empty_like(s, dtype=np.int64); r[np.argsort(-s)] = np.arange(len(s))
        out += 1.0 / (k + r + 1)
    return out

CAP = re.compile(r"\b[A-Z][\w'’&.-]*(?:\s+[A-Z][\w'’&.-]*){0,3}")
STOP = {"which", "what", "who", "did", "does", "do", "is", "was", "were", "after", "before", "between", "has", "have", "the", "a",
        "in", "on", "according", "considering", "based", "given", "both", "how", "when", "where", "while", "from", "by", "as", "if", "are"}
def entities(text):
    out = set()
    for m in CAP.finditer(text):
        w = m.group(0).strip(" .").split()
        while w and w[0].lower() in STOP: w = w[1:]
        if w: out.add(" ".join(w).lower())
    return out

def main():
    t0 = time.time()
    corpus, queries = load()
    print(len(corpus), "articles;", len(queries), "queries;", collections.Counter(q["question_type"] for q in queries))
    print("article fields:", list(corpus[0].keys()))
    chunks = chunk(corpus)
    by_article = collections.defaultdict(list)
    for i, c in enumerate(chunks): by_article[c["a"]].append(i)
    title_idx = {norm(a["title"]): i for i, a in enumerate(corpus)}
    url_idx = {a["url"]: i for i, a in enumerate(corpus)}
    sources = sorted({a["source"] for a in corpus}, key=len, reverse=True)
    print(len(chunks), "chunks;", len(sources), "sources")

    Q = [q for q in queries if q["question_type"] != "null_query" and not held_out(q)]
    n_held = sum(1 for q in queries if held_out(q))
    print("tuning queries:", len(Q), "| held-out (untouched):", n_held)
    qtext = [q["query"] for q in Q]

    def meta(c):
        a = corpus[c["a"]]
        return f"Source: {a['source']}. Title: {a['title']}. Published: {a.get('published_at','')}. {c['text']}"
    plain = [c["text"] for c in chunks]; withmeta = [meta(c) for c in chunks]

    from sentence_transformers import SentenceTransformer
    model = SentenceTransformer("BAAI/bge-small-en-v1.5")
    emb = lambda t, **kw: model.encode(t, batch_size=64, normalize_embeddings=True, show_progress_bar=False, **kw)
    Ep = emb(plain); Em = emb(withmeta)
    Eq = emb(["Represent this sentence for searching relevant passages: " + q for q in qtext])
    Dp = Eq @ Ep.T; Dm = Eq @ Em.T
    Bp = bm25_matrix(plain)(qtext); Bm = bm25_matrix(withmeta)(qtext)
    print("encoded in", round(time.time() - t0), "s")

    # ---- graph: Source -> Article -> Chunk, Article -> Entity ----
    art_src = [a["source"] for a in corpus]
    src_chunks = collections.defaultdict(list)
    for i, c in enumerate(chunks): src_chunks[art_src[c["a"]]].append(i)
    src_chunks = {s: np.array(v) for s, v in src_chunks.items()}
    art_ents = [entities(a["title"] + ". " + a["body"]) for a in corpus]
    ent_arts = collections.defaultdict(set)
    for ai, es in enumerate(art_ents):
        for e in es: ent_arts[e].add(ai)
    chunk_art = np.array([c["a"] for c in chunks])

    def named_sources(q):
        found, low = [], q.lower()
        for s in sources:
            if s.lower() in low:
                found.append(s); low = low.replace(s.lower(), " ")
        return found

    def graph_rank(qi, base, use_ents):
        q = qtext[qi]; S = named_sources(q)
        b = base.copy()
        if use_ents:
            src_low = {s.lower() for s in S}
            qe = [e for e in entities(q) if e not in src_low and e in ent_arts and len(ent_arts[e]) <= 60]
            if qe:
                cnt = np.zeros(len(corpus))
                for e in qe:
                    for ai in ent_arts[e]: cnt[ai] += 1
                b = b * (1 + 0.5 * cnt[chunk_art] / len(qe))
        if not S:
            return list(np.argsort(-b)[:K])
        per = [list(src_chunks[s][np.argsort(-b[src_chunks[s]])][:K]) for s in S]
        out = []
        for r in range(K):
            for p in per:
                if r < len(p) and p[r] not in out: out.append(p[r])
        for c in np.argsort(-b)[:K]:
            if c not in out: out.append(int(c))
        return out[:K]

    systems = collections.OrderedDict()
    systems["bm25 (plain chunks)"] = lambda i: list(np.argsort(-Bp[i])[:K])
    systems["vector (plain chunks)"] = lambda i: list(np.argsort(-Dp[i])[:K])
    systems["vector (chunks + metadata)  <- fair baseline"] = lambda i: list(np.argsort(-Dm[i])[:K])
    systems["hybrid rrf (chunks + metadata)"] = lambda i: list(np.argsort(-rrf(Dm[i], Bm[i]))[:K])
    systems["graph: source->article->chunk"] = lambda i: graph_rank(i, rrf(Dm[i], Bm[i]), False)
    systems["graph: + entity co-mention"] = lambda i: graph_rank(i, rrf(Dm[i], Bm[i]), True)

    gold = [gold_chunks(q, corpus, chunks, by_article, title_idx, url_idx) for q in Q]
    print("queries naming >=1 source:", sum(1 for q in qtext if named_sources(q)), "of", len(Q))
    res = {}
    for name, f in systems.items():
        rows = collections.defaultdict(list)
        for i, q in enumerate(Q):
            m = score(f(i), gold[i])
            rows["all"].append(m); rows[q["question_type"]].append(m)
        res[name] = {g: {k: round(float(np.mean([r[k] for r in v])), 4) for k in v[0]} | {"n": len(v)} for g, v in rows.items()}
    print("\n| system | hits@10 | mrr@10 | map@10 | evidence_recall@10 | all_evidence@10 |\n|---|---|---|---|---|---|")
    for name, r in res.items():
        a = r["all"]; print(f"| {name} | {a['hits@10']} | {a['mrr@10']} | {a['map@10']} | {a['evidence_recall@10']} | {a['all_evidence@10']} |")
    print("\nby type (all_evidence@10):")
    for name, r in res.items():
        print(" ", name, {g: v["all_evidence@10"] for g, v in r.items() if g != "all"})
    json.dump(res, open("gate_results.json", "w"), indent=1)

if __name__ == "__main__":
    main()
