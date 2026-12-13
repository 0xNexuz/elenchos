"""Developer probe: time direct Cypher reads of the SelfGraph layout on HydraDB."""
import os, sys, time, json
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from elenchos.ingest import open_graph
g = open_graph(); ns = g.namespace
def run(name, q, params=None, show=2):
    t = time.time()
    try:
        r = g.run_cypher(q, {"ns": ns, **(params or {})})
        rows = r.rows
        print(f"{name}: {len(rows)} rows in {time.time() - t:.1f}s; sample: {json.dumps(rows[:show], default=str)[:700]}", flush=True)
        return rows
    except Exception as e:
        print(f"{name}: FAILED after {time.time() - t:.1f}s: {type(e).__name__}: {str(e)[:300]}", flush=True)
run("edge sample", "MATCH (a:Entity)-[r:RELATES]->(b:Entity) WHERE r.ns = $ns RETURN a.sid AS f, b.sid AS t, r.doc AS doc, r.type AS type LIMIT 2")
run("edge keys", "MATCH (a:Entity)-[r:RELATES]->(b:Entity) WHERE r.ns = $ns RETURN keys(r) AS k LIMIT 1")
run("node keys", "MATCH (n:Entity) WHERE n.ns = $ns RETURN keys(n) AS k, n.sid AS sid LIMIT 2")
run("published", "MATCH (a:Entity)-[r:RELATES]->(b:Entity) WHERE r.ns = $ns AND r.type = 'PUBLISHED' RETURN a.sid AS f, b.sid AS t")
run("mentions", "MATCH (a:Entity)-[r:RELATES]->(b:Entity) WHERE r.ns = $ns AND r.type = 'MENTIONS' RETURN a.sid AS f, b.sid AS t")
run("mentions page", "MATCH (a:Entity)-[r:RELATES]->(b:Entity) WHERE r.ns = $ns AND r.type = 'MENTIONS' RETURN a.sid AS f, b.sid AS t SKIP 0 LIMIT 5000")
run("one article", "MATCH (a:Entity {sid: 'article:a7'})-[r:RELATES]->(b:Entity) WHERE r.type = 'MENTIONS' RETURN b.sid AS t, b.name AS name, b.type AS type")
run("entities", "MATCH (n:Entity) WHERE n.ns = $ns RETURN n.sid AS id, n.name AS name, n.type AS type")
run("entity docs page", "MATCH (n:Entity) WHERE n.ns = $ns RETURN n.sid AS id, n.doc AS doc SKIP 0 LIMIT 3")
t = time.time(); n = g.neighbors("article:a7", depth=1, direction="out", types=["MENTIONS"], limit=1000); print(f"neighbors(article:a7): {len(n.neighbors)} in {time.time() - t:.1f}s", flush=True)
t = time.time(); n = g.neighbors("publisher:techcrunch", depth=1, direction="out", types=["PUBLISHED"], limit=1000); print(f"neighbors(publisher): {len(n.neighbors)} in {time.time() - t:.1f}s", flush=True)
g.close()
