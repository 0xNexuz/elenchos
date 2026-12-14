"""Answer stage on the held-out split: same LLM, same prompt, same top-10 budget for vector RAG, BM25 and the graph system.

Reports accuracy, cost per question and latency per question.
"""
import argparse, concurrent.futures as cf, json, os, re, threading, time, urllib.error, urllib.request

# Provider: Anthropic when ANTHROPIC_API_KEY is set, otherwise OpenRouter. Same model, prompt and budget for every system.
PROVIDER = "anthropic" if os.environ.get("ANTHROPIC_API_KEY") else "openrouter"
MODEL = os.environ.get("ELENCHOS_LLM") or ("claude-haiku-5-5" if PROVIDER == "anthropic" else "deepseek/deepseek-v4-flash-0731")
MAX_TOKENS = int(os.environ.get("ELENCHOS_MAX_TOKENS", "900" if PROVIDER == "anthropic" else "1500"))
# Anthropic list price for claude-haiku-5-5, USD per million tokens (platform.claude.com/docs/en/about-claude/pricing, Dec 2026).
PRICE_IN, PRICE_OUT = float(os.environ.get("ELENCHOS_PRICE_IN", "0.10")), float(os.environ.get("ELENCHOS_PRICE_OUT", "0.50"))
SPEND_CAP_USD = float(os.environ.get("ELENCHOS_SPEND_CAP_USD", "2.0"))  # hard stop for one run
SYSTEM = ("You answer questions using only the news passages provided. Reply with the answer only: a name, a short phrase, "
          "or Yes/No. If the passages do not contain enough information to answer, reply exactly: Insufficient information.")
_spent, _lock = [0.0], threading.Lock()


class SpendCapReached(RuntimeError):
    pass


def prompt(item, system_name):
    parts = [f"[{i + 1}] {c['source']} | {c['title']} | {c['published_at']}\n{c['text']}" for i, c in enumerate(item["contexts"][system_name])]
    return "Passages:\n\n" + "\n\n".join(parts) + f"\n\nQuestion: {item['query']}\nAnswer:"


def _post(url, headers, body):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:300]}") from None


def _once(system, user, budget):
    """One completion -> (text, finish_reason, cost_usd, prompt_tokens, completion_tokens)."""
    if PROVIDER == "anthropic":
        d = _post("https://api.anthropic.com/v1/messages", {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
                  {"model": MODEL, "max_tokens": budget, "system": system, "messages": [{"role": "user", "content": user}]})  # this model no longer accepts temperature
        u = d.get("usage", {}); pi, po = u.get("input_tokens", 0), u.get("output_tokens", 0)
        text = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
        return text.strip(), d.get("stop_reason"), (pi * PRICE_IN + po * PRICE_OUT) / 1e6, pi, po
    d = _post("https://openrouter.ai/api/v1/chat/completions", {"Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}", "X-Title": "elenchos"},
              {"model": MODEL, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}], "temperature": 0, "max_tokens": budget, "usage": {"include": True}})
    if "choices" not in d:
        raise RuntimeError(str(d)[:300])
    u = d.get("usage", {}); ch = d["choices"][0]
    return (ch["message"].get("content") or "").strip(), ch.get("finish_reason"), float(u.get("cost") or 0.0), u.get("prompt_tokens", 0), u.get("completion_tokens", 0)


def call(messages, retries=4):
    """One answer. An empty reply is retried with a larger budget; if still empty it is returned empty and counted under
    "blank", never hidden. Stops the whole run once the spend cap is reached."""
    system = next((m["content"] for m in messages if m["role"] == "system"), "")
    user = next(m["content"] for m in messages if m["role"] == "user")
    err, budget, cost = None, MAX_TOKENS, 0.0
    for attempt in range(retries):
        with _lock:
            if _spent[0] >= SPEND_CAP_USD:
                raise SpendCapReached(f"spend cap of ${SPEND_CAP_USD:.2f} reached")
        try:
            t = time.perf_counter()
            text, finish, c, pi, po = _once(system, user, budget)
            cost += c
            with _lock:
                _spent[0] += c
            out = {"text": text, "seconds": time.perf_counter() - t, "finish": finish, "cost_usd": cost, "prompt_tokens": pi, "completion_tokens": po, "attempts": attempt + 1}
            if text or attempt == retries - 1:
                return out
            budget *= 3; err = RuntimeError(f"empty reply, finish_reason={finish}")
        except SpendCapReached:
            raise
        except Exception as e:  # retry transient failures, then record the miss honestly
            err = e
            if "HTTP 4" in str(e) and "HTTP 429" not in str(e):
                break  # bad request, auth or credit: retrying will not help
            time.sleep(2 ** attempt)
    return {"text": "", "seconds": 0.0, "cost_usd": cost, "prompt_tokens": 0, "completion_tokens": 0, "finish": None, "attempts": retries, "error": str(err)[:300]}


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
    ap.add_argument("--systems", default="vector_rag,bm25,graph"); ap.add_argument("--name", default="answers")
    a = ap.parse_args()
    print(f"answer stage: {PROVIDER} / {MODEL}, spend cap ${SPEND_CAP_USD:.2f}", flush=True)
    items = json.load(open(os.path.join(a.out, "contexts_test.json")))
    limit = int(os.environ.get("ELENCHOS_LIMIT_QUESTIONS", "0"))
    if limit:
        items = items[:limit]
    out = {"provider": PROVIDER, "model": MODEL, "questions": len(items), "spend_cap_usd": SPEND_CAP_USD,
           "cost_basis": "tokens x list price" if PROVIDER == "anthropic" else "as billed by OpenRouter", "systems": {}}
    rows = []
    for name in [n for n in a.systems.split(",") if n in items[0]["contexts"]]:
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
    out["cost_usd_total"] = round(_spent[0], 4)
    json.dump(out, open(os.path.join(a.out, a.name + ".json"), "w"), indent=1)
    json.dump(rows, open(os.path.join(a.out, a.name + "_detail.json"), "w"))


if __name__ == "__main__":
    main()
