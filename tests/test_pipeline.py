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
