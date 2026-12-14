"""End-to-end on a synthetic six-article corpus with the embedded store. Proves the wiring, not the benchmark."""
import json, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(__file__))


def test_end_to_end(tmp_path):
    env = dict(os.environ, ELENCHOS_DATA=os.path.join(ROOT, "tests", "fixtures"), ELENCHOS_STORE="kuzu", ELENCHOS_CACHE=str(tmp_path / "c"))
    subprocess.run([sys.executable, "-m", "elenchos.evalrun", "--test-embedder", "--out", str(tmp_path)], cwd=ROOT, env=env, check=True)
    r = json.load(open(tmp_path / "retrieval.json"))
    assert r["ingest"]["articles"] == 6 and r["ingest"]["entities_linked"] > 0
    assert r["test_extra"]["questions_naming_a_publisher"] > 0 and r["graph"]["mention_edges"] > 0
    assert r["test"]["graph"]["all"]["all_evidence@10"] >= r["test"]["vector_rag"]["all"]["all_evidence@10"]


def test_split_is_frozen():
    sys.path.insert(0, ROOT)
    from elenchos import data
    q = [{"query": f"q{i}"} for i in range(1000)]
    held = [x for x in q if data.is_held_out(x)]
    assert len(held) == 206 and data.split_fingerprint(q).startswith("63e22cc855852c81")


def test_split_rule_is_pinned():
    """The held-out rule itself, on literal strings: changing the hash or the modulus breaks this."""
    import hashlib
    from elenchos import data
    for text in ("Who reported it first?", "Did TechCrunch and The Verge agree?", "a", "b", "c", "d", "e", "f", "g"):
        assert data.is_held_out({"query": text}) == (int(hashlib.sha256(text.encode()).hexdigest(), 16) % 5 == 0)
    assert data.HELD_OUT_MODULUS == 5
    reported = json.load(open(os.path.join(ROOT, "benchmark", "reported.json")))
    assert reported["split_fingerprint"] == json.load(open(os.path.join(ROOT, "results", "retrieval.json")))["held_out_fingerprint"]


def test_entity_and_connect_endpoints(tmp_path, monkeypatch):
    """Trace a name and connect two names, served from a real SelfGraph store."""
    monkeypatch.setenv("ELENCHOS_DATA", os.path.join(ROOT, "tests", "fixtures"))
    monkeypatch.setenv("ELENCHOS_STORE", "kuzu")
    monkeypatch.setenv("ELENCHOS_KUZU_PATH", str(tmp_path / "kz"))
    import time
    from starlette.testclient import TestClient
    from elenchos import data, ingest
    import elenchos.app as A
    corpus, _ = data.load()
    g = ingest.open_graph()
    ingest.ingest(g, corpus, log=lambda *a, **k: None)
    monkeypatch.setattr(A, "open_graph", lambda: g)
    with TestClient(A.app) as c:
        for _ in range(60):
            h = c.get("/health").json()
            if h["ready"] or h["error"]:
                break
            time.sleep(0.5)
        assert h["ready"], h
        names = [e["name"] for e in g.export_facts()["entities"] if e["id"].split(":")[0] in ("thing", "person", "organization")]
        r = c.get("/api/entity", params={"name": names[0]})
        assert r.status_code == 200 and r.json()["articles"] >= 1 and r.json()["timeline"][0]["publisher"]
        assert c.get("/api/entity", params={"name": "nobody at all"}).status_code == 404
        r = c.get("/api/connect", params={"a": names[0], "b": names[1]})
        assert r.status_code == 200 and "shared" in r.json() and "bridges" in r.json()
        assert c.get("/api/connect", params={"a": names[0], "b": ""}).status_code == 400
        # bring your own articles: SelfGraph ingests pasted text into a separate namespace, and the tools switch to it
        sample = json.load(open(os.path.join(ROOT, "scripts", "sample_case.json")))
        made = c.post("/api/case", json=sample).json()
        assert made["articles"] == 3 and made["entities_linked"] > 5 and made["publishers"] == ["Harbor Ledger", "The Quay Report"]
        r = c.post("/api/ask", json={"case": made["case"], "question": "According to Harbor Ledger and The Quay Report, why did Tomas Reyes step down?"}).json()
        assert [p["publisher"] for p in r["path"]] == ["Harbor Ledger", "The Quay Report"] and {x["source"] for x in r["sources"]} == {"Harbor Ledger", "The Quay Report"}
        r = c.get("/api/connect", params={"case": made["case"], "a": "Dana Whitlock", "b": "Marlow Capital"}).json()
        assert r["shared_count"] == 1
        assert c.get("/api/entity", params={"case": "gone", "name": "Port Avel"}).status_code == 404
        assert c.post("/api/case", json={"articles": [{"publisher": "x", "text": "short"}]}).status_code == 400
