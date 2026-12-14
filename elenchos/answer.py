"""Answer stage on the held-out split: same LLM, same prompt, same top-10 budget for vector RAG, BM25 and the graph system.

Reports accuracy, cost per question (as billed by OpenRouter) and latency per question.
"""
import argparse, concurrent.futures as cf, json, os, re, time, urllib.request

MODEL = os.environ.get("ELENCHOS_LLM", "deepseek/deepseek-v4-flash-0731")  # dated snapshot, pinned for reruns
URL = "https://openrouter.ai/api/v1/chat/completions"
MAX_TOKENS = int(os.environ.get("ELENCHOS_MAX_TOKENS", "1500"))  # room for a reasoning model to think and still answer
SYSTEM = ("You answer questions using only the news passages provided. Reply with the answer only: a name, a short phrase, "
          "or Yes/No. If the passages do not contain enough information to answer, reply exactly: Insufficient information.")


def prompt(item, system_name):
    parts = [f"[{i + 1}] {c['source']} | {c['title']} | {c['published_at']}\n{c['text']}" for i, c in enumerate(item["contexts"][system_name])]
    return "Passages:\n\n" + "\n\n".join(parts) + f"\n\nQuestion: {item['query']}\nAnswer:"


def call(messages, retries=4):
    """One chat completion. A reply that comes back empty (the model spent its budget on reasoning) is retried with a
    larger budget; if it is still empty it is returned empty and counted under "blank", never hidden."""
    err, budget = None, MAX_TOKENS
    for attempt in range(retries):
        try:
            body = json.dumps({"model": MODEL, "messages": messages, "temperature": 0, "max_tokens": budget, "usage": {"include": True}}).encode()
            req = urllib.request.Request(URL, data=body, headers={"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}", "Content-Type": "application/json",
                                                                  "X-Title": "elenchos"})
            t = time.perf_counter()
            with urllib.request.urlopen(req, timeout=180) as r:
                d = json.load(r)
            if "choices" not in d:
                raise RuntimeError(str(d)[:300])
            u = d.get("usage", {}); ch = d["choices"][0]
            out = {"text": (ch["message"].get("content") or "").strip(), "seconds": time.perf_counter() - t, "finish": ch.get("finish_reason"),
                   "cost_usd": float(u.get("cost") or 0.0), "prompt_tokens": u.get("prompt_tokens", 0), "completion_tokens": u.get("completion_tokens", 0), "attempts": attempt + 1}
            if out["text"] or attempt == retries - 1:
                return out
            budget *= 3; err = RuntimeError(f"empty reply, finish_reason={out['finish']}")
        except Exception as e:  # retry transient failures, then record the miss honestly
            err = e; time.sleep(2 ** attempt)
    return {"text": "", "seconds": 0.0, "cost_usd": 0.0, "prompt_tokens": 0, "completion_tokens": 0, "finish": None, "attempts": retries, "error": str(err)[:200]}


def norm(s):
    return re.sub(r"[^a-z0-9 ]", " ", s.lower()).split()


def correct(pred, gold):
    p, g = norm(pred), norm(gold)
    if not p:
        return False
    if g[:1] == ["insufficient"]:
        return p[:1] == ["insufficient"]
    if g in (["yes"], ["no"]):
        return p[:1] == g
    return " ".join(g) in " ".join(p)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--out", default="results"); ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    if not MODEL:
        raise SystemExit("Set ELENCHOS_LLM to an OpenRouter model id")
    items = json.load(open(os.path.join(a.out, "contexts_test.json")))
    limit = int(os.environ.get("ELENCHOS_LIMIT_QUESTIONS", "0"))
    if limit:
        items = items[:limit]
    out = {"model": MODEL, "questions": len(items), "systems": {}}
    rows = []
    for name in [n for n in ("vector_rag", "bm25", "graph") if n in items[0]["contexts"]]:
        with cf.ThreadPoolExecutor(a.workers) as ex:
            res = list(ex.map(lambda it: call([{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt(it, name)}]), items))
        ok = [correct(r["text"], it["answer"]) for r, it in zip(res, items)]
        by = {}
        for t in sorted({it["question_type"] for it in items}):
            idx = [i for i, it in enumerate(items) if it["question_type"] == t]
            by[t] = {"accuracy": round(sum(ok[i] for i in idx) / len(idx), 4), "n": len(idx)}
        lat = sorted(r["seconds"] for r in res)
        out["systems"][name] = {"accuracy": round(sum(ok) / len(ok), 4), "by_type": by, "errors": sum(1 for r in res if r.get("error")), "blank": sum(1 for r in res if not r["text"]),
                                "retried": sum(1 for r in res if r.get("attempts", 1) > 1), "completion_tokens_mean": round(sum(r["completion_tokens"] for r in res) / len(res)),
                                "cost_usd_per_question": round(sum(r["cost_usd"] for r in res) / len(res), 6), "cost_usd_total": round(sum(r["cost_usd"] for r in res), 4),
                                "llm_latency_s_mean": round(sum(lat) / len(lat), 3), "llm_latency_s_p95": round(lat[int(0.95 * (len(lat) - 1))], 3),
                                "prompt_tokens_mean": round(sum(r["prompt_tokens"] for r in res) / len(res))}
        for it, r, o in zip(items, res, ok):
            rows.append({"system": name, "query": it["query"], "gold": it["answer"], "pred": r["text"], "correct": o, "type": it["question_type"]})
        print(name, json.dumps(out["systems"][name]), flush=True)
        first_error = next((r["error"] for r in res if r.get("error")), None)
        if first_error:
            print("  first error:", first_error, flush=True)
    failed = max(v["errors"] for v in out["systems"].values())
    if failed > 0.02 * len(items):  # a run with failed calls is not a result; do not write it over a good one
        raise SystemExit(f"{failed} of {len(items)} LLM calls failed (see the error above: usually credit or rate limits). No answer results written.")
    json.dump(out, open(os.path.join(a.out, "answers.json"), "w"), indent=1)
    json.dump(rows, open(os.path.join(a.out, "answers_detail.json"), "w"))


if __name__ == "__main__":
    main()
