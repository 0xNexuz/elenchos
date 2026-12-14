"""Developer probe: does SelfGraph ingest/export time on HydraDB grow faster than the data? Compares with embedded Kuzu."""
import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import selfgraph
from selfgraph import SyncSelfGraph
from elenchos import data

N, STEP = int(os.environ.get("N", "160")), 20
corpus, _ = data.load()
print("selfgraph", getattr(selfgraph, "__version__", "?"), flush=True)


def run(name, store):
    g = SyncSelfGraph(store, namespace="scaling")
    t0 = time.time(); last = t0; ents = 0
    for i, a in enumerate(corpus[:N]):
        r = g.insert.text(a["body"], source_id=f"a{i}")
        ents += len(r.entities)
        if (i + 1) % STEP == 0:
            now = time.time()
            print(f"{name}: articles {i + 1 - STEP + 1}-{i + 1}: {(now - last) / STEP:.2f} s/article (entities so far {ents})", flush=True)
            last = now
    print(f"{name}: ingest total {time.time() - t0:.0f}s", flush=True)
    t = time.time(); f = g.export_facts(); ne = len(f["entities"] if isinstance(f, dict) else f.entities); nr = len(f["relations"] if isinstance(f, dict) else f.relations)
    print(f"{name}: export_facts {time.time() - t:.1f}s for {ne} entities, {nr} relations", flush=True)
    t = time.time()
    for q in ["Sam Altman OpenAI board", "FTX fraud trial", "Epic Games Google lawsuit"]:
        g.search(q, k=10)
    print(f"{name}: search {(time.time() - t) / 3:.2f} s/query", flush=True)
    g.close()


which = sys.argv[1]
if which == "kuzu":
    from selfgraph import KuzuStore
    run("kuzu", KuzuStore("/tmp/scaling.kuzu"))
else:
    from selfgraph import HydraDBStore
    run("hydradb", HydraDBStore("bolt://127.0.0.1:7687", auth=("neo4j", open(".hydradb/auth-token").read().strip())))
