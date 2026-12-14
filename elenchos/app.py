"""The product: ask a cross-publisher question, get an answer with its graph path and its sources.

Every question makes live reads against HydraDB (through SelfGraph) for the publishers it names. Run with:
    uvicorn elenchos.app:app --host 0.0.0.0 --port 8000
"""
import collections, datetime, json, os, threading, time

import numpy as np
from starlette.applications import Starlette
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from . import data, systems
from .index import BM25
from .graph import GraphIndex
from .ingest import open_graph, publisher_id

DAILY_CAP_USD = float(os.environ.get("ELENCHOS_DAILY_CAP_USD", "0.50"))
PER_MINUTE = int(os.environ.get("ELENCHOS_PER_MINUTE", "6"))
S = {"ready": False, "error": None, "stage": "starting", "spent": collections.defaultdict(float), "hits": collections.defaultdict(list), "lock": threading.Lock()}


def boot():
    try:
        S["stage"] = "loading articles"
        corpus, queries = data.load(); chunks = data.chunk(corpus)
        S.update(corpus=corpus, chunks=chunks, chunk_article=np.array([c["a"] for c in chunks]))
        S["bm"] = BM25([data.chunk_with_metadata(corpus, c) for c in chunks])
        S["examples"] = [q["query"] for q in queries if not data.is_held_out(q) and q["question_type"] != "null_query"][:400:57]
        S["stage"] = "connecting to HydraDB"
        for attempt in range(60):
            try:
                S["graph"] = open_graph(); break
            except Exception as e:
                S["stage"] = f"waiting for HydraDB ({type(e).__name__})"; time.sleep(3)
        S["stage"] = "reading the graph from HydraDB"
        S["gi"] = GraphIndex(S["graph"], corpus, chunks, mentions=False)  # entity edges are read per question
        S["stage"], S["ready"] = "ready", True
    except Exception as e:
        S["error"] = f"{type(e).__name__}: {e}"[:300]


def live_articles(gi, publisher):
    """Live hop for this question: Publisher -PUBLISHED-> Article, read from HydraDB now."""
    t = time.perf_counter()
    with S["lock"]:
        r = S["graph"].neighbors(publisher_id(publisher), depth=1, direction="out", types=["PUBLISHED"], limit=1000)
    arts = set()
    for n in r.neighbors:
        if n.entity.id.startswith("article:a"):
            arts.add(int(n.entity.id.split(":a")[1]))
    return arts, (time.perf_counter() - t) * 1000


async def health(request):
    return JSONResponse({"ready": S["ready"], "stage": S["stage"], "error": S["error"], "graph": getattr(S.get("gi"), "stats", None)})


async def examples(request):
    return JSONResponse({"examples": S.get("examples", []), "publishers": sorted(S["gi"].publishers) if S["ready"] else []})


async def ask(request):
    if not S["ready"]:
        return JSONResponse({"error": f"Still starting: {S['stage']}", "detail": S["error"]}, status_code=503)
    body = await request.json()
    q = str(body.get("question", "")).strip()[:1200]
    if len(q) < 8:
        return JSONResponse({"error": "Ask a full question that names at least one publisher."}, status_code=400)
    ip = (request.headers.get("x-forwarded-for") or request.client.host or "?").split(",")[0].strip()
    now = time.time(); S["hits"][ip] = [t for t in S["hits"][ip] if now - t < 60]
    if len(S["hits"][ip]) >= PER_MINUTE:
        return JSONResponse({"error": "Too many questions in a minute. Try again shortly."}, status_code=429)
    S["hits"][ip].append(now)
    gi, corpus, chunks = S["gi"], S["corpus"], S["chunks"]
    t0 = time.perf_counter()
    plan, graph_ms = gi.plan(q), 0.0
    for st in plan:  # replace the startup copy with a live read for the publishers in this question
        arts, ms = live_articles(gi, st["publisher"]); graph_ms += ms
        dated = {a for a in arts if gi.article_date.get(a) in set(st["date"])} if st["date"] else set()
        st["articles"] = dated or arts
    rows = S["bm"].scores([q] + [st["clause"] for st in plan])
    ranked = systems.graph(rows[0], rows[1:], plan, S["chunk_article"])
    t1 = time.perf_counter()
    with S["lock"]:  # live hop: Article -MENTIONS-> Entity for the articles this answer draws on
        gi.ensure_mentions(S["graph"], sorted({int(chunks[c]["a"]) for c in ranked}))
    graph_ms += (time.perf_counter() - t1) * 1000
    retrieval_ms = (time.perf_counter() - t0) * 1000
    ctx = [{"source": corpus[chunks[c]["a"]]["source"], "title": corpus[chunks[c]["a"]]["title"], "published_at": (corpus[chunks[c]["a"]].get("published_at") or "")[:10],
            "url": corpus[chunks[c]["a"]]["url"], "text": chunks[c]["text"], "article": int(chunks[c]["a"])} for c in ranked]
    out = {"question": q, "path": [{"publisher": st["publisher"], "articles": len(st["articles"]), "date": st["date"], "clause": st["clause"].strip()[:160]} for st in plan],
           "shared_entities": gi.bridges(ranked), "sources": ctx, "graph_ms": round(graph_ms, 1), "retrieval_ms": round(retrieval_ms, 1), "answer": None}
    day = datetime.date.today().isoformat()
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("OPENROUTER_API_KEY")):
        out["note"] = "No LLM key is configured on this deployment, so only the path and sources are shown."
    elif S["spent"][day] >= DAILY_CAP_USD:
        out["note"] = "Today's answer budget for this demo is used up. The path and sources below are still live."
    else:
        from . import answer as A
        try:
            r = A.call([{"role": "system", "content": A.SYSTEM}, {"role": "user", "content": A.prompt({"query": q, "contexts": {"graph": ctx}}, "graph")}], retries=2)
            S["spent"][day] += r["cost_usd"]
            out.update(answer=r["text"] or None, llm_seconds=round(r["seconds"], 2), cost_usd=round(r["cost_usd"], 6), model=A.MODEL)
            if not r["text"]:
                out["note"] = "The model returned no answer. " + str(r.get("error", ""))[:120]
        except Exception as e:
            out["note"] = f"Answer unavailable: {type(e).__name__}"
    return JSONResponse(out)


async def home(request):
    return HTMLResponse(open(os.path.join(os.path.dirname(__file__), "app.html"), encoding="utf-8").read())


threading.Thread(target=boot, daemon=True).start()
app = Starlette(routes=[Route("/", home), Route("/health", health), Route("/api/examples", examples), Route("/api/ask", ask, methods=["POST"])])
