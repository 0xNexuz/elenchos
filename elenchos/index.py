"""Shared scoring for every system: one embedding model, one BM25, same chunks."""
import hashlib, os
import numpy as np

EMBED_MODEL = os.environ.get("ELENCHOS_EMBED_MODEL", "BAAI/bge-small-en-v1.5")
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
CACHE = os.environ.get("ELENCHOS_CACHE", ".cache")


class Embedder:
    def __init__(self):
        self._m = None

    def _model(self):
        if self._m is None:
            from sentence_transformers import SentenceTransformer
            self._m = SentenceTransformer(EMBED_MODEL)
        return self._m

    def encode(self, texts, tag):
        key = hashlib.sha256((EMBED_MODEL + tag + "\x00".join(texts)).encode()).hexdigest()[:24]
        path = os.path.join(CACHE, f"emb-{key}.npy")
        if os.path.exists(path):
            return np.load(path)
        v = self._model().encode(texts, batch_size=64, normalize_embeddings=True, show_progress_bar=False)
        os.makedirs(CACHE, exist_ok=True); np.save(path, v)
        return v

    def encode_queries(self, qs):
        return self.encode([QUERY_PREFIX + q for q in qs], "q")

    def seconds_per_query(self, qs, n=32):
        """Uncached embedding time, so latency is honest even when the vectors come from the cache."""
        import time
        sample = [QUERY_PREFIX + q for q in qs[:n]]
        t = time.perf_counter(); self._model().encode(sample, batch_size=1, normalize_embeddings=True, show_progress_bar=False)
        return (time.perf_counter() - t) / max(1, len(sample))


class HashEmbedder:
    """Deterministic stand-in for unit tests only (no model download)."""
    def encode(self, texts, tag=""):
        out = np.zeros((len(texts), 256), dtype=np.float32)
        for i, t in enumerate(texts):
            for w in t.lower().split():
                out[i, int(hashlib.md5(w.strip(".,?!:;'\"").encode()).hexdigest(), 16) % 256] += 1
        return out / np.maximum(np.linalg.norm(out, axis=1, keepdims=True), 1e-9)

    def encode_queries(self, qs):
        return self.encode(qs)

    def seconds_per_query(self, qs, n=32):
        return 0.0


class BM25:
    def __init__(self, texts, k1=1.2, b=0.75):
        import scipy.sparse as sp
        from sklearn.feature_extraction.text import CountVectorizer
        self.cv = CountVectorizer(lowercase=True, token_pattern=r"(?u)\b\w+\b")
        tf = self.cv.fit_transform(texts).astype(np.float32).tocoo()
        n = tf.shape[0]; dl = np.asarray(tf.tocsr().sum(1)).ravel(); avg = dl.mean()
        df = np.bincount(tf.col, minlength=tf.shape[1])
        idf = np.log(1 + (n - df + 0.5) / (df + 0.5))
        w = idf[tf.col] * tf.data * (k1 + 1) / (tf.data + k1 * (1 - b + b * dl[tf.row] / avg))
        self.M = sp.csr_matrix((w, (tf.row, tf.col)), shape=tf.shape).T.tocsr()

    def scores(self, queries):
        q = self.cv.transform(queries); q.data[:] = 1.0
        return (q @ self.M).toarray()


def rrf(*rows, k=60):
    out = np.zeros(len(rows[0]), dtype=np.float64)
    for s in rows:
        r = np.empty(len(s), dtype=np.int64); r[np.argsort(-s)] = np.arange(len(s))
        out += 1.0 / (k + r + 1)
    return out
