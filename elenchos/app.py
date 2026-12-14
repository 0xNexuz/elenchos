"""The product: ask a cross-publisher question, get an answer with its graph path and its sources.

Every question makes live reads against HydraDB (through SelfGraph) for the publishers it names. Run with:
    uvicorn elenchos.app:app --host 0.0.0.0 --port 8000
"""
import collections, datetime, json, os, re, threading, time

import numpy as np
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import HTMLResponse, JSONResponse
from starlette.routing import Route

from . import data, systems
from .index import BM25
from .graph import GraphIndex
from . import ingest as ingest_mod
from .ingest import open_graph, publisher_id

DAILY_CAP_USD = float(os.environ.get("ELENCHOS_DAILY_CAP_USD", "0.50"))
PER_MINUTE = int(os.environ.get("ELENCHOS_PER_MINUTE", "6"))
LAM = float(os.environ.get("ELENCHOS_LAM", "4.0"))  # the value make eval chose on the tuning split (results/retrieval.json: chosen_lam)
EXAMPLE_ENTITIES = ["Sam Bankman-Fried", "OpenAI", "Sam Altman", "Taylor Swift", "Epic Games", "Caroline Ellison", "Binance", "Elon Musk"]
S = {"ready": False, "error": None, "stage": "starting", "spent": collections.defaultdict(float), "hits": collections.defaultdict(list), "reads": collections.defaultdict(list), "lock": threading.Lock()}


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


def live_articles(C, publisher):
    """Live hop for this question: Publisher -PUBLISHED-> Article, read from HydraDB now."""
    t = time.perf_counter()
    with C["lock"]:
        r = C["graph"].neighbors(publisher_id(publisher), depth=1, direction="out", types=["PUBLISHED"], limit=1000)
    arts = set()
    for n in r.neighbors:
        if n.entity.id.startswith("article:a"):
            arts.add(int(n.entity.id.split(":a")[1]))
    return arts, (time.perf_counter() - t) * 1000


async def health(request):
    return JSONResponse({"ready": S["ready"], "stage": S["stage"], "error": S["error"], "graph": getattr(S.get("gi"), "stats", None)})


async def examples(request):
    return JSONResponse({"examples": S.get("examples", []), "entities": EXAMPLE_ENTITIES, "publishers": sorted(S["gi"].publishers) if S["ready"] else []})


def _limited(request):
    """Trace and connect have their own, looser budget so browsing does not use up a visitor's questions."""
    ip = (request.headers.get("x-forwarded-for") or request.client.host or "?").split(",")[0].strip()
    now = time.time(); S["reads"][ip] = [t for t in S["reads"][ip] if now - t < 60]
    if len(S["reads"][ip]) >= PER_MINUTE * 5:
        return True
    S["reads"][ip].append(now)
    return False


def _article(i, C=None):
    a = (C or S)["corpus"][i]
    return {"id": i, "publisher": a["source"], "title": a["title"], "date": (a.get("published_at") or "")[:10], "url": a["url"]}


CASES = collections.OrderedDict()   # case files people built from their own articles; newest last, in memory only
MAX_CASES, MAX_ARTICLES, MAX_CHARS, CASES_PER_HOUR = 12, 8, 20000, 4
CASE_TYPES = ("Person", "Organization", "Product", "Work", "Event", "Place", "Facility", "Law", "Group", "Thing")


def _ip(request):
    return (request.headers.get("x-forwarded-for") or request.client.host or "?").split(",")[0].strip()


def _open_case_graph(cid):
    """A separate SelfGraph namespace in the same HydraDB, so a visitor's articles never mix with the news corpus."""
    from selfgraph import SyncSelfGraph
    if os.environ.get("ELENCHOS_STORE") == "kuzu":
        from selfgraph import KuzuStore
        store = KuzuStore(":memory:")
    else:
        from selfgraph import HydraDBStore
        token = os.environ.get("HYDRADB_TOKEN") or open(os.environ.get("HYDRADB_TOKEN_FILE", ".hydradb/auth-token")).read().strip()
        store = HydraDBStore(os.environ.get("HYDRADB_URI", "bolt://127.0.0.1:7687"), auth=("neo4j", token))
    return SyncSelfGraph(store, namespace=f"case-{cid}")


def _build_case(cid, corpus):
    t0 = time.time(); quiet = lambda *a, **k: None
    g = _open_case_graph(cid)
    stats, tiers = ingest_mod.ingest(g, corpus, log=quiet)   # SelfGraph.insert.text on every article, then the publisher and mention edges
    chunks = data.chunk(corpus)
    gi = GraphIndex(g, corpus, chunks, log=quiet, mentions=False)
    gi.types, gi.min_shared = CASE_TYPES, 1
    return {"corpus": corpus, "chunks": chunks, "chunk_article": np.array([c["a"] for c in chunks]), "gi": gi, "graph": g, "lock": threading.Lock(),
            "bm": BM25([data.chunk_with_metadata(corpus, c) for c in chunks]),
            "info": {"case": cid, "articles": len(corpus), "publishers": sorted({a["source"] for a in corpus}), "entities_linked": stats.get("entities_linked", 0),
                     "relations_extracted": stats.get("relations_extracted", 0), "extraction": tiers, "seconds": round(time.time() - t0, 1)}}


async def new_case(request):
    """Bring your own articles: SelfGraph turns the pasted text into a graph in HydraDB, in its own namespace."""
    if not S["ready"]:
        return JSONResponse({"error": f"Still starting: {S['stage']}"}, status_code=503)
    try:
        body = await request.json(); raw = body.get("articles")
    except Exception:
        raw = None
    if not isinstance(raw, list) or not 2 <= len(raw) <= MAX_ARTICLES:
        return JSONResponse({"error": f"Paste between 2 and {MAX_ARTICLES} articles."}, status_code=400)
    corpus = []
    for n, x in enumerate(raw, 1):
        x = x if isinstance(x, dict) else {}
        pub, title, text, date = (str(x.get(k, "")).strip() for k in ("publisher", "title", "text", "date"))
        if not 2 <= len(pub) <= 60 or not re.fullmatch(r"[\w .,&'’|-]+", pub):
            return JSONResponse({"error": f"Article {n}: give the publisher's name (letters and numbers, up to 60 characters)."}, status_code=400)
        if not 200 <= len(text) <= MAX_CHARS:
            return JSONResponse({"error": f"Article {n}: the text must be between 200 and {MAX_CHARS:,} characters."}, status_code=400)
        if date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            return JSONResponse({"error": f"Article {n}: write the date as YYYY-MM-DD, or leave it empty."}, status_code=400)
        corpus.append({"source": pub, "title": (title or f"Article {n}")[:200], "published_at": date, "body": text, "url": ""})
    ip, now = _ip(request), time.time()
    S["case_hits"] = [(i, t) for i, t in S.get("case_hits", []) if now - t < 3600]
    if sum(1 for i, _ in S["case_hits"] if i == ip) >= CASES_PER_HOUR:
        return JSONResponse({"error": "You have built several case files this hour. Try again later."}, status_code=429)
    S["case_hits"].append((ip, now))
    cid = os.urandom(6).hex()
    try:
        C = await run_in_threadpool(_build_case, cid, corpus)
    except Exception as e:
        return JSONResponse({"error": f"Could not build the graph: {type(e).__name__}"}, status_code=500)
    CASES[cid] = C
    while len(CASES) > MAX_CASES:
        _, old = CASES.popitem(last=False)
        try: old["graph"].close()
        except Exception: pass
    return JSONResponse(C["info"])


def _ctx(case):
    """The news corpus, or a visitor's own case file. Returns (context, error response)."""
    if not S["ready"]:
        return None, JSONResponse({"error": f"Still starting: {S['stage']}", "detail": S["error"]}, status_code=503)
    if not case:
        return S, None
    C = CASES.get(str(case))
    if not C:
        return None, JSONResponse({"error": "This case file is no longer on the server (they are kept in memory for a short time). Build it again."}, status_code=404)
    return C, None


async def entity(request):
    """Timeline for one entity: every article that mentions it, by date and publisher, read from HydraDB now."""
    C, err = _ctx(request.query_params.get("case"))
    if err:
        return err
    if _limited(request):
        return JSONResponse({"error": "Too many requests in a minute. Try again shortly."}, status_code=429)
    name = str(request.query_params.get("name", "")).strip()[:80]
    if len(name) < 2:
        return JSONResponse({"error": "Type a person, company or product named in the articles."}, status_code=400)
    gi = C["gi"]; t0 = time.perf_counter()
    with C["lock"]:
        hit = gi.resolve(C["graph"], name)
        if not hit:
            return JSONResponse({"error": f"Nothing in the graph is named \"{name}\". Names must match how the articles write them."}, status_code=404)
        ids, shown, etype, arts = hit
        co, sampled = gi.co_mentioned(C["graph"], arts, exclude=ids)
    timeline = sorted((_article(a, C) for a in arts), key=lambda x: x["date"])
    pubs = collections.Counter(x["publisher"] for x in timeline)
    own = re.sub(r"['’]s$", "", shown).lower()
    return JSONResponse({"entity": {"ids": sorted(ids), "name": shown, "type": etype}, "articles": len(timeline), "timeline": timeline[:80],
                         "publishers": pubs.most_common(), "connected": [c | {"count": len(c["articles"])} for c in co if c["name"].lower() != own and c["name"].lower() not in own],
                         "connected_from_articles": sampled, "graph_ms": round((time.perf_counter() - t0) * 1000, 1)})


async def connect(request):
    """How two entities connect: articles that mention both, or a third entity that shares articles with each."""
    C, err = _ctx(request.query_params.get("case"))
    if err:
        return err
    if _limited(request):
        return JSONResponse({"error": "Too many requests in a minute. Try again shortly."}, status_code=429)
    a, b = (str(request.query_params.get(k, "")).strip()[:80] for k in ("a", "b"))
    if len(a) < 2 or len(b) < 2:
        return JSONResponse({"error": "Give two names."}, status_code=400)
    gi = C["gi"]; t0 = time.perf_counter()
    with C["lock"]:
        ha, hb = gi.resolve(C["graph"], a), gi.resolve(C["graph"], b)
        missing = [n for n, h in ((a, ha), (b, hb)) if not h]
        if missing:
            return JSONResponse({"error": "Not in the graph: " + ", ".join(missing)}, status_code=404)
        shared = sorted(ha[3] & hb[3], key=lambda i: C["corpus"][i].get("published_at") or "")
        bridges = []
        if not shared:
            named = CASE_TYPES if C is not S else {"Person", "Organization", "Product", "Work"}  # in the news corpus a nationality or a city ties everything to everything
            ca, _ = gi.co_mentioned(C["graph"], ha[3], exclude=ha[0] | hb[0], cap=14, top=60, types=named)
            cb, _ = gi.co_mentioned(C["graph"], hb[3], exclude=ha[0] | hb[0], cap=14, top=60, types=named)
            bykey = {c["name"].lower(): c for c in cb}
            for c in ca:
                o = bykey.get(c["name"].lower())
                if o:
                    bridges.append({"name": c["name"], "type": c["type"], "with_a": [_article(i, C) for i in c["articles"] if i in ha[3]][:3],
                                    "with_b": [_article(i, C) for i in o["articles"] if i in hb[3]][:3],
                                    "strength": min(len(c["articles"]), len(o["articles"]))})
            outlets = {x.get("source", "").lower() for x in C["corpus"]}  # an outlet naming itself ties nothing
            bridges = sorted((x for x in bridges if x["with_a"] and x["with_b"] and x["name"].lower() not in outlets), key=lambda x: -x["strength"])[:8]
    return JSONResponse({"a": {"name": ha[1], "type": ha[2], "articles": len(ha[3])}, "b": {"name": hb[1], "type": hb[2], "articles": len(hb[3])},
                         "shared": [_article(i, C) for i in shared][:40], "shared_count": len(shared), "bridges": bridges,
                         "graph_ms": round((time.perf_counter() - t0) * 1000, 1)})


async def ask(request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    C, err = _ctx(body.get("case"))
    if err:
        return err
    q = str(body.get("question", "")).strip()[:1200]
    if len(q) < 8:
        return JSONResponse({"error": "Ask a full question that names at least one publisher."}, status_code=400)
    ip = _ip(request)
    now = time.time(); S["hits"][ip] = [t for t in S["hits"][ip] if now - t < 60]
    if len(S["hits"][ip]) >= PER_MINUTE:
        return JSONResponse({"error": "Too many questions in a minute. Try again shortly."}, status_code=429)
    S["hits"][ip].append(now)
    gi, corpus, chunks = C["gi"], C["corpus"], C["chunks"]
    t0 = time.perf_counter()
    plan, graph_ms = gi.plan(q), 0.0
    for st in plan:  # replace the startup copy with a live read for the publishers in this question
        arts, ms = live_articles(C, st["publisher"]); graph_ms += ms
        dated = {a for a in arts if gi.article_date.get(a) in set(st["date"])} if st["date"] else set()
        st["articles"] = dated or arts
    rows = C["bm"].scores([q] + [st["clause"] for st in plan])
    ranked = systems.graph(rows[0], rows[1:], plan, C["chunk_article"], lam=LAM)
    t1 = time.perf_counter()
    with C["lock"]:  # live hop: Article -MENTIONS-> Entity for the articles this answer draws on
        gi.ensure_mentions(C["graph"], sorted({int(chunks[c]["a"]) for c in ranked}))
    graph_ms += (time.perf_counter() - t1) * 1000
    retrieval_ms = (time.perf_counter() - t0) * 1000
    ctx = [{"source": corpus[chunks[c]["a"]]["source"], "title": corpus[chunks[c]["a"]]["title"], "published_at": (corpus[chunks[c]["a"]].get("published_at") or "")[:10],
            "url": corpus[chunks[c]["a"]]["url"], "text": chunks[c]["text"], "article": int(chunks[c]["a"])} for c in ranked]
    out = {"question": q, "path": [{"publisher": st["publisher"], "articles": len(st["articles"]), "date": st["date"], "clause": st["clause"].strip()[:160]} for st in plan],
           "shared_entities": gi.bridges(ranked), "sources": ctx, "lam": LAM, "graph_ms": round(graph_ms, 1), "retrieval_ms": round(retrieval_ms, 1), "answer": None}
    day = datetime.date.today().isoformat()
    if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("OPENROUTER_API_KEY")):
        out["note"] = "No LLM key is configured on this deployment, so only the path and sources are shown."
    elif S["spent"][day] >= DAILY_CAP_USD:
        out["note"] = "Today's answer budget for this demo is used up. The path and sources below are still live."
    else:
        from . import answer as A
        try:
            r = await run_in_threadpool(A.call, [{"role": "system", "content": A.SYSTEM}, {"role": "user", "content": A.prompt({"query": q, "contexts": {"graph": ctx}}, "graph")}], 2)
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
app = Starlette(routes=[Route("/", home), Route("/health", health), Route("/api/examples", examples), Route("/api/ask", ask, methods=["POST"]), Route("/api/entity", entity), Route("/api/connect", connect), Route("/api/case", new_case, methods=["POST"])])
