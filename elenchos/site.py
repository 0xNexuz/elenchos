"""Builds the static explorer from a finished eval run. Every answer, path and passage on the page is real output
from results/ (held-out split); nothing is hand-written or simulated."""
import argparse, html, json, os

PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Elenchos: cross-examine the news</title>
<style>
:root{--bg:#f6f4ef;--ink:#1b1a17;--mute:#6b665c;--line:#dcd7cb;--card:#fffdf8;--ok:#1f6f43;--bad:#a23a2a;--acc:#8a5a00}
@media(prefers-color-scheme:dark){:root{--bg:#141310;--ink:#ece8dd;--mute:#9b9589;--line:#2f2c25;--card:#1c1a16;--ok:#6cc08f;--bad:#e08a79;--acc:#e0b25a}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 Georgia,'Times New Roman',serif}
header,main{max-width:1100px;margin:0 auto;padding:20px}h1{font-size:28px;margin:0 0 4px}h2{font-size:18px;margin:0 0 8px}
p.lede{color:var(--mute);margin:0 0 16px;max-width:70ch}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px;margin:16px 0}
.stat{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px}.stat b{font-size:24px;display:block}
.stat span{color:var(--mute);font:13px/1.3 system-ui,sans-serif}
.controls{display:flex;gap:8px;flex-wrap:wrap;margin:16px 0;font:14px system-ui,sans-serif}
select,input,button{font:inherit;padding:8px 10px;border:1px solid var(--line);border-radius:6px;background:var(--card);color:var(--ink)}
input{flex:1;min-width:220px}button{cursor:pointer}button:focus-visible,select:focus-visible,input:focus-visible{outline:2px solid var(--acc)}
.q{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px;margin:12px 0}
.q h2{font-weight:normal}.meta{font:13px system-ui,sans-serif;color:var(--mute);margin-bottom:8px}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:16px}@media(max-width:760px){.cols{grid-template-columns:1fr}}
.sys h3{font:600 13px system-ui,sans-serif;letter-spacing:.04em;text-transform:uppercase;margin:0 0 6px;color:var(--mute)}
.ans{font-size:18px;margin:0 0 8px}.ok{color:var(--ok)}.bad{color:var(--bad)}
.path{font:13px/1.5 system-ui,sans-serif;border-left:3px solid var(--acc);padding-left:10px;margin:8px 0}
.path code{background:none;color:var(--acc)}
details{border-top:1px solid var(--line);padding:6px 0;font:14px/1.45 system-ui,sans-serif}summary{cursor:pointer}
details p{margin:6px 0;color:var(--mute)}a{color:var(--acc)}.pager{display:flex;gap:8px;align-items:center;font:14px system-ui,sans-serif}
</style></head><body><header>
<h1>Elenchos</h1><p class="lede">Cross-examine the news. Each question names its publishers; their PUBLISHED edges in HydraDB (written through SelfGraph) decide which articles are in play, and every answer shows its path and its sources. This page is a record of one evaluation run, not a live app. Below are all __N__ held-out MultiHop-RAG questions, answered by the graph system and by vector RAG with the same LLM.</p>
<div class="stats" id="stats"></div>
<div class="controls"><input id="search" type="search" placeholder="Filter questions" aria-label="Filter questions">
<select id="type" aria-label="Question type"><option value="">All types</option></select>
<select id="show" aria-label="Outcome"><option value="">All outcomes</option><option value="gw">Graph right, vector wrong</option><option value="vw">Vector right, graph wrong</option><option value="bw">Both wrong</option><option value="br">Both right</option></select></div>
<div class="pager"><button id="prev">Previous</button><span id="pos"></span><button id="next">Next</button></div></header>
<main id="list"></main>
<script>
const D=__DATA__;const PER=10;let page=0,rows=D.items;
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const st=document.getElementById('stats');
D.stats.forEach(s=>{st.insertAdjacentHTML('beforeend',`<div class="stat"><b>${esc(s[0])}</b><span>${esc(s[1])}</span></div>`)});
const ty=document.getElementById('type');[...new Set(D.items.map(i=>i.t))].forEach(t=>ty.insertAdjacentHTML('beforeend',`<option>${esc(t)}</option>`));
function sys(it,k,label){const a=it[k];const pass=a.c.map((ci,n)=>{const c=D.chunks[ci];const ar=D.articles[c[0]];
 return `<details><summary>[${n+1}] ${esc(ar[0])} · ${esc(ar[1])}</summary><p>${esc(c[1])}</p><p><a href="${esc(ar[2])}" rel="noopener">${esc(ar[2])}</a> · ${esc(ar[3])}</p></details>`}).join('');
 let path='';if(k==='g'){const pl=it.plan.map(p=>`<code>${esc(p[0])}</code> → PUBLISHED → ${p[1]} article${p[1]==1?'':'s'}${p[2]?' dated '+esc(p[2]):''} → passages`).join('<br>');
  const br=a.b.length?('<br>Shared across the retrieved articles: '+a.b.map(esc).join(', ')):'';path=`<div class="path">${pl||'No publisher named in the question: ranked over all articles'}${br}</div>`}
 return `<div class="sys"><h3>${label}</h3><p class="ans ${a.ok?'ok':'bad'}">${esc(a.p||'(no answer)')} ${a.ok?'✓':'✗'}</p>${path}${pass}</div>`}
function render(){const el=document.getElementById('list');const slice=rows.slice(page*PER,(page+1)*PER);
 el.innerHTML=slice.map(it=>`<article class="q"><div class="meta">${esc(it.t)} · gold answer: <b>${esc(it.a)}</b></div><h2>${esc(it.q)}</h2><div class="cols">${sys(it,'g','Graph (HydraDB + SelfGraph)')}${sys(it,'v','Vector RAG')}</div></article>`).join('')||'<p>No questions match.</p>';
 document.getElementById('pos').textContent=`${rows.length?page*PER+1:0}–${Math.min(rows.length,(page+1)*PER)} of ${rows.length}`}
function filter(){const s=document.getElementById('search').value.toLowerCase(),t=ty.value,o=document.getElementById('show').value;
 rows=D.items.filter(i=>(!s||i.q.toLowerCase().includes(s))&&(!t||i.t===t)&&(!o||(o==='gw'&&i.g.ok&&!i.v.ok)||(o==='vw'&&!i.g.ok&&i.v.ok)||(o==='bw'&&!i.g.ok&&!i.v.ok)||(o==='br'&&i.g.ok&&i.v.ok)));page=0;render()}
['search','type','show'].forEach(id=>document.getElementById(id).addEventListener('input',filter));
document.getElementById('prev').onclick=()=>{if(page>0){page--;render();scrollTo(0,0)}};
document.getElementById('next').onclick=()=>{if((page+1)*PER<rows.length){page++;render();scrollTo(0,0)}};render();
</script></body></html>"""


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--results", default="results"); ap.add_argument("--out", default="site")
    a = ap.parse_args()
    ctx = json.load(open(os.path.join(a.results, "contexts_test.json")))
    ans = json.load(open(os.path.join(a.results, "answers_detail.json")))
    summ = json.load(open(os.path.join(a.results, "answers.json")))
    ret = json.load(open(os.path.join(a.results, "retrieval.json")))
    pred = {(r["system"], r["query"]): r for r in ans}
    chunks, cidx, articles, aidx, items = [], {}, [], {}, []
    for it in ctx:
        if ("graph", it["query"]) not in pred:
            continue
        row = {"q": it["query"], "a": it["answer"], "t": it["question_type"], "plan": [[p["publisher"], p.get("articles", 0), ", ".join(p.get("date", []))] for p in it["plan"]]}
        for key, name in (("g", "graph"), ("v", "vector_rag")):
            ids = []
            for c in it["contexts"][name]:
                if c["article"] not in aidx:
                    aidx[c["article"]] = len(articles); articles.append([c["source"], c["title"], c["url"], c["published_at"][:10]])
                if c["chunk"] not in cidx:
                    cidx[c["chunk"]] = len(chunks); chunks.append([aidx[c["article"]], c["text"]])
                ids.append(cidx[c["chunk"]])
            p = pred[(name, it["query"])]
            row[key] = {"p": p["pred"], "ok": p["correct"], "c": ids, "b": [b["name"] for b in it["bridges"][name]]}
        items.append(row)
    g, v = summ["systems"]["graph"], summ["systems"]["vector_rag"]
    b = summ["systems"].get("bm25")
    also = f"; BM25 keyword search scores {100 * b['accuracy']:.1f}%" if b else ""
    rg, rv = ret["test"]["graph"]["all"], ret["test"]["vector_rag"]["all"]
    stats = [[f"{100 * g['accuracy']:.1f}% vs {100 * v['accuracy']:.1f}%", f"Answer accuracy, graph vs vector RAG ({summ['questions']} held-out questions, {summ['model']}){also}"],
             [f"{100 * rg['all_evidence@10']:.1f}% vs {100 * rv['all_evidence@10']:.1f}%", "Questions with every piece of evidence in the top 10"],
             [f"${g['cost_usd_per_question']:.5f} vs ${v['cost_usd_per_question']:.5f}", "LLM cost per question"],
             [f"{g['llm_latency_s_mean']:.2f}s vs {v['llm_latency_s_mean']:.2f}s", "Mean LLM latency per question"]]
    data = json.dumps({"items": items, "chunks": chunks, "articles": articles, "stats": stats}, ensure_ascii=False).replace("</", "<\\/")
    os.makedirs(a.out, exist_ok=True)
    open(os.path.join(a.out, "index.html"), "w", encoding="utf-8").write(PAGE.replace("__N__", str(len(items))).replace("__DATA__", data))
    print("site:", len(items), "questions,", len(chunks), "passages,", round(len(data) / 1e6, 1), "MB")


if __name__ == "__main__":
    main()
