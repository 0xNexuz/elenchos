"""Developer helper: dump corpus, embeddings and the SelfGraph graph (read back out of HydraDB) for offline tuning. Not part of make eval."""
import json, os, sys, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from elenchos import data
from elenchos.index import Embedder
from elenchos.ingest import open_graph, ingest

out = sys.argv[1]; os.makedirs(out, exist_ok=True)
corpus, queries = data.load(); chunks = data.chunk(corpus)
g = open_graph()
print("ingest", ingest(g, corpus))
t = time.time(); facts = g.export_facts(); print("export_facts", round(time.time() - t, 1), "s", {k: len(v) for k, v in facts.items() if isinstance(v, list)})
slim = {"entities": [{"id": e["id"], "type": e.get("type"), "name": e.get("name"), "aliases": e.get("aliases", [])} for e in facts["entities"]],
        "relations": [[r["from_entity"], r["type"], r["to_entity"]] for r in facts["relations"]]}
json.dump(slim, open(f"{out}/graph.json", "w")); g.close()
emb = Embedder()
np.save(f"{out}/E_plain.npy", emb.encode([c["text"] for c in chunks], "plain").astype(np.float16))
np.save(f"{out}/E_meta.npy", emb.encode([data.chunk_with_metadata(corpus, c) for c in chunks], "meta").astype(np.float16))
np.save(f"{out}/E_query.npy", emb.encode_queries([q["query"] for q in queries if not data.is_held_out(q)]).astype(np.float16))
json.dump(corpus, open(f"{out}/corpus.json", "w")); json.dump([q for q in queries if not data.is_held_out(q)], open(f"{out}/MultiHopRAG.json", "w"))  # tuning split only
