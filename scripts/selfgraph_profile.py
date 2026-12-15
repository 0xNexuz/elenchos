"""Developer probe: which HydraDBStore statements take the time as the graph grows (hydra-db/selfgraph#1508)."""
import collections, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from selfgraph import HydraDBStore, SyncSelfGraph
from selfgraph.stores import hydradb as H
from elenchos import data

N, STEP = int(os.environ.get("N", "320")), 40
corpus, _ = data.load()
stats = collections.defaultdict(lambda: [0, 0.0, 0])
orig = H.HydraDBStore._exec
seen = {}; calls = []; pool = set(); last_q = [None]; big = []


async def timed(self, query, params=None):
    t = time.perf_counter()
    try:
        r = await orig(self, query, params)
    finally:
        key = re.sub(r"\s+", " ", query)[:150]
        if "IN $in0" in query or "IS NOT NULL" in query or "MATCH (n:Thing) WHERE n.id IN" in query:
            seen[key[:60]] = (query, dict(params or {}))
        if "`target_id` IN $in0" in query:
            calls.append((len(params["in0"]), time.perf_counter() - t, len(r.rows) if "r" in dir() and hasattr(r, "rows") else -1)); pool.update(params["in0"]); last_q[0] = (query, dict(params))
            if calls[-1][2] > 200 or calls[-1][1] > 0.5:
                big.append((list(params["in0"]), calls[-1][2], calls[-1][1]))
        s = stats[key]; s[0] += 1; s[1] += time.perf_counter() - t
    try:
        s[2] += len(r.rows) if hasattr(r, "rows") else len(r)
    except Exception:
        pass
    return r

H.HydraDBStore._exec = timed
if os.environ.get("IN_SEEK"):
    H._IN_SEEK = int(os.environ["IN_SEEK"])
print("IN_SEEK", getattr(H, "_IN_SEEK", None), flush=True)
g = SyncSelfGraph(HydraDBStore("bolt://127.0.0.1:7687", auth=("neo4j", open(".hydradb/auth-token").read().strip())), namespace="profile", extraction=os.environ.get("TIER", "regex"))
last = time.time()
for i, a in enumerate(corpus[:N]):
    g.insert.text(a["body"], source_id=f"a{i}")
    if (i + 1) % STEP == 0:
        now = time.time(); total = sum(s[1] for s in stats.values())
        print(f"\n== articles {i + 2 - STEP}-{i + 1}: {(now - last) / STEP:.2f} s/article, {total / STEP:.2f} s/article inside store statements, {sum(s[0] for s in stats.values()) / STEP:.0f} statements/article", flush=True)
        for k, s in sorted(stats.items(), key=lambda kv: -kv[1][1])[:9]:
            print(f"  {s[1] / STEP:7.3f} s/article  {s[0] / STEP:6.1f} calls/article  {1000 * s[1] / s[0]:8.1f} ms/call  rows/call {s[2] / s[0]:7.1f}  {k}", flush=True)
        stats.clear(); last = time.time()
g.close()



print("\nEvidence target_id lookups in the last quarter of calls, by rows returned:")
part = calls[-len(calls) // 4:]
for lo, hi in ((0, 5), (6, 20), (21, 50), (51, 100), (101, 200), (201, 100000)):
    xs = [ms for n, ms, rows in part if lo <= rows <= hi]
    if xs:
        print(f"  rows {lo}-{hi}: {len(xs)} calls, mean {1000 * sum(xs) / len(xs):.0f} ms, median {1000 * sorted(xs)[len(xs) // 2]:.0f} ms, max {1000 * max(xs):.0f} ms", flush=True)

