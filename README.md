# Elenchos

**Cross-examine the news.** Ask what different publishers reported about the same thing. The answer comes pinned to the publishers it came from, the articles behind them, and the passages you can read yourself.

![Elenchos answering a cross-publisher question on the live app](docs/ask.jpg)

Built for *Prove It: the HydraDB Hackathon* (news and intel track). The graph lives in [HydraDB](https://github.com/hydra-db/hydradb); [SelfGraph](https://github.com/hydra-db/selfgraph) turns the article text into that graph.

| | |
|---|---|
| **Use it** | https://elenchos-zj3l.onrender.com (free tier: the first request after idle takes about a minute to wake) |
| **Headline** | 76.9% answer accuracy on 511 held-out questions. Vector RAG: 52.4%. Keyword search: 68.3%. Same passages, same LLM, same prompt. |
| **Rerun it** | `benchmark/run.sh` (or `make eval`; `make baselines` for the two extra baseline rows). Harness guide: [`benchmark/`](benchmark/README.md) |
| **Evidence** | [eval run 49246998753](https://github.com/0xNexuz/elenchos/actions/runs/49246998753) at commit `bc7ddaf`; its output is in `results/` |

## What the app does

Four things, all reading HydraDB live on every request:

1. **Cross-examine.** Type a question that names publishers ("according to TechCrunch and The Verge..."). The app splits it at each publisher, follows `Publisher -PUBLISHED-> Article` in the graph, narrows by publication date when the question gives one, ranks passages inside those articles only, and has the LLM answer from ten passages. You see the path, the entities those articles share, and every source.
2. **Trace a name.** Type a person or company. The app follows `Article -MENTIONS-> Entity` backwards and lays out every article that names it by date and publisher, plus who is named alongside it. No LLM.
3. **Connect two names.** Type two names. The app returns the articles that name both. If none do, it looks one step further for a third name that appears with each of them, and shows the article on each side. No LLM.

| Trace a name | Connect two names |
|---|---|
| ![Timeline of every article naming one person](docs/trace.jpg) | ![The articles that name both of two people or companies](docs/connect.jpg) |

Screenshots are of the deployed app, taken by `scripts/film.py` in CI.
4. **Your own articles.** Paste 2 to 8 articles (publisher, date, headline, text). `SelfGraph.insert.text` turns each one into a graph at that moment, in a separate HydraDB namespace, and the three tools above then run on your articles instead of the benchmark corpus. There is a button that loads three invented sample articles.

Trace and Connect run on entities that SelfGraph extracted from the article text. Cross-examine runs on edges written from article metadata. The section "Read these before trusting the tables" says exactly which is which.

## Result

Benchmark: [MultiHop-RAG](https://github.com/yixuantt/MultiHop-RAG) (609 news articles, 2,556 multi-hop questions with gold answers and gold evidence). Every system ranks the same 5,727 passages and gets the same top-10 budget, the same LLM (`claude-haiku-5-5`, Anthropic API) and the same prompt. Numbers are on the 511 held-out questions.

| System | Answer accuracy | All evidence in top 10 | Evidence recall@10 | LLM cost / question | LLM latency / question |
|---|---|---|---|---|---|
| Vector RAG (bge-small, passages with metadata) | 52.4% | 15.9% | 44.3% | $0.00056 | 1.53 s |
| Vector RAG + the same publisher and date filter | 66.5% | 29.4% | 57.1% | $0.00058 | 1.70 s |
| Hybrid (vector + BM25) | 60.5% | 28.3% | 57.4% | $0.00056 | 1.53 s |
| BM25 keyword search | 68.3% | 33.3% | 61.9% | $0.00057 | 1.51 s |
| **Elenchos (graph plan over HydraDB edges)** | **76.9%** | **43.0%** | **71.3%** | $0.00058 | 1.59 s |

Answer accuracy by question type:

| Type | n | Vector RAG | BM25 | Elenchos |
|---|---|---|---|---|
| Inference | 167 | 62.3% | 77.2% | 86.2% |
| Comparison | 171 | 38.0% | 59.6% | 69.0% |
| Temporal | 115 | 35.7% | 52.2% | 63.5% |
| Null (no answer in corpus) | 58 | 100% | 100% | 100% |

- The hybrid and filtered-vector answer rows come from a later run ([baselines run 49270708851](https://github.com/0xNexuz/elenchos/actions/runs/49270708851), `make baselines`, $0.58) with the same model, prompt and scorer; that run re-derived retrieval and checked it is identical to the reported run. The other three rows were not rerun.
- No call failed and no answer was blank in this run. The whole answer stage (1,533 calls) cost $0.87.
- Cost is tokens times Anthropic's list price for the model ($0.10 per million input, $0.50 per million output), not an invoice.
- Retrieval latency, measured two ways. In the eval, the graph is read from HydraDB once at startup (27 s for all edges), after which planning and BM25 scoring take 0.5 ms per question; vector RAG spends 26.7 ms embedding each question. That 0.5 ms does not include any HydraDB read. In the live app every question reads HydraDB again: about 0.4 to 1 s per question once warm, 3 s at times, and up to 6.4 s on an instance that has just woken, on Render's free CPU. The live figure is the honest per-question cost of the graph.
- Evidence metrics are over the 453 held-out questions that have evidence; answer accuracy is over all 511.
- The model does not accept a temperature setting, so a rerun can move answer accuracy by a point or two.

### Earlier answer runs

An earlier run with a different model (`deepseek/deepseek-v4-flash-0731`) reported 66.3% / 58.9% / 48.3%. About a quarter of its answers were blank because the model spent its token budget on reasoning, and it predates the publication-date hop. Those numbers are superseded; the bug is fixed and blanks are now counted in `results/answers.json`.

## Read these before trusting the tables

- **The margin over the rule's baseline is 24.5 points of answer accuracy. Over the strongest baseline we ran (keyword search) it is 8.6, and over vector RAG given the same publisher and date filter it is 10.4.** Plain vector RAG is the weakest system here.
- **A metadata filter gets a vector index part of the way.** Vector RAG with the same publisher and date filter goes from 15.9% to 29.4% on retrieval. It still trails plain BM25. The remaining gap to 43.0% is BM25 scoring plus splitting the question at each publisher.
- **The edges that matter are simple.** `Publisher -PUBLISHED-> Article` and the article's publication date. They are written to HydraDB through `SelfGraph.insert.facts` from the corpus metadata; SelfGraph did not extract them from text. Ranking uses the article sets read back from HydraDB, so the system cannot run without the graph, but a table keyed by publisher would return the same sets.
- **SelfGraph's text extraction does not drive ranking.** It produced 29,444 entities and 6,534 relations between them (spaCy tier), plus our 55,820 `Article -MENTIONS-> Entity` links. We tried four ways to use them for retrieval (entity boost, cross-publisher bridging, shared-entity join, seeded entity search). Each made tuning-split retrieval worse, so they are off. The entities are used only to list what the retrieved articles have in common.
- **MultiHop-RAG has no official test split.** See the next section.
- **Answer scoring is string matching**, as in the benchmark paper: yes/no must match, other answers must contain the gold string. Graph-system answers average 5 words (the longest is 77), so a long answer that happens to contain the gold string can count as correct. The prompt and scorer are identical across systems, but this is a lenient scorer. Counting an answer only when it is also no longer than the gold answer plus five words gives 70.1% for Elenchos, 63.0% for BM25 and 48.1% for vector RAG: lower numbers, same order.
- **Filtering this benchmark by publisher and date is not new.** [Multi-Meta-RAG](https://arxiv.org/abs/2406.13213) (Poliakov and Shvai, 2024) filters a vector store on the news source and date that an LLM extracts from the question, and reports large gains on MultiHop-RAG. Elenchos differs in three ways: the filter is a graph hop instead of a database filter, the question is split into one clause per publisher so each publisher gets its own ranking, and no LLM is used before the answer step. Our own row "Vector RAG + the same publisher and date filter" is the closest thing here to their method.
- **The headline run restored the ingested HydraDB store from CI cache** instead of ingesting again. A cold ingest is run 49163921768 (46 minutes).
- **The filtered-vector baseline ranks every publisher's articles with the whole-question embedding.** It gets the filter but not the per-publisher clause split, which slightly understates it.
- **No reranker baseline** was run, and the vector baseline uses a small embedding model (bge-small). A stronger embedder or a reranker would narrow the gap to vector RAG. BM25, not vector RAG, is the baseline to judge this against.

## The held-out split

The benchmark ships as one file, so the split was frozen before any tuning: a question is held out when `sha256(question) % 5 == 0` (511 of 2,556). The rule is in `elenchos/data.py` from the first pipeline commit, unit tests pin the rule and the fingerprint, and every run prints the split fingerprint (`6cd528478a0cb3c6…`). The one tuned parameter (`lam`, the weight of the whole question next to the publisher's clause) is chosen on the other 2,045 questions inside `make eval`, then applied to the held-out set. Design choices were explored offline on the tuning questions only. The held-out retrieval numbers have been printed by several CI runs as the pipeline changed, so they are not a single blind evaluation. One design change landed after held-out numbers had been seen: the publication-date hop, which moved held-out all-evidence@10 from 40.4% to 43.0%. It was chosen on the tuning split (temporal questions 37.8% to 42.9% there), but it is not a blind result. Without it the graph system was already ahead of BM25 (40.4% against 33.3%).

## How it works

1. **Ingest.** Each article goes through `SelfGraph.insert.text` (spaCy extraction, no LLM), which writes entities and relations to HydraDB. `SelfGraph.insert.facts` adds `Publisher -PUBLISHED-> Article` (with the publication date on the article) and `Article -MENTIONS-> Entity`.
2. **Read the graph.** At startup the pipeline reads each publisher's `PUBLISHED` neighbours and each article's `MENTIONS` neighbours from HydraDB with SelfGraph's `neighbors` call.
3. **Plan.** A question is split at each publisher it names into steps: publisher, the clause that follows it, and that publisher's articles from the graph, narrowed to a publication date when the clause states one.
4. **Rank.** For each step, only passages of those articles are ranked, by BM25 on the clause backed off to the whole question. Steps are interleaved to fill ten passages.
5. **Answer.** The LLM answers from those ten passages. The output lists the steps taken, the entities the retrieved articles share, and every source with its URL.

## Reproduce

Needs Docker, Python 3.11 and an Anthropic API key (an OpenRouter key also works).

```bash
make install          # Python deps and the spaCy model
make test             # unit tests on a synthetic corpus, embedded store
make hydradb          # single HydraDB node in Docker, data in .hydradb/
ANTHROPIC_API_KEY=... make eval   # ingest -> tune -> held-out retrieval -> answer accuracy, cost, latency
make retrieval        # the retrieval numbers only (no key, no LLM)
make site             # the static explorer in site/
make ask Q="Which company, according to TechCrunch and The Verge, ...?"
```

`make eval` downloads MultiHop-RAG from Hugging Face. On a GitHub Actions runner a cold run takes over an hour: 46 minutes of that is ingest into HydraDB ([cold run 49163921768](https://github.com/0xNexuz/elenchos/actions/runs/49163921768)), about 12 minutes is embedding passages for the vector baseline. A second run skips ingest (the graph carries a completion marker). The CI runs linked above restored the ingested HydraDB store and the embeddings from cache. The answer stage costs about $0.90 per full run and stops itself at a $2 spend cap (`ELENCHOS_SPEND_CAP_USD`).

HydraDB image, pinned in the Makefile: `ghcr.io/hydra-db/hydradb@sha256:6edb164cfe06015443bbc67003c68ee5e04e42b2d4f088779867ff1654b9bc0b`. SelfGraph 0.3.0.

## Limits

- Ingest into HydraDB slows as the graph grows (about 0.5 s per article at the start, 8 s by article 480). The same ingest on SelfGraph's embedded store takes under ten minutes.
- `SelfGraph.export_facts` took 44 minutes on HydraDB at this size, and per-question `search` calls were too slow for 2,556 questions. The pipeline reads edges with typed `neighbors` calls instead (27 s for the whole graph).
- Design exploration used a copy of the graph built on SelfGraph's embedded store, not the HydraDB copy. The reported runs use HydraDB.
- 36 of the 511 held-out questions name no publisher in the corpus; for those the system is plain BM25.
- The deployed app (`deploy/`, `render.yaml`) runs HydraDB and the web app in one container and reads the graph live per request. It is capped at $0.50 of LLM spend per day and 6 questions per minute per visitor.
- Trace and Connect match names exactly as the articles write them. There is no alias resolution, so "SBF" and "Sam Bankman-Fried" are different entities.
- Your own articles: text only (no link fetching), 2 to 8 per case file, kept in server memory and dropped after a short while. The deployed image has no spaCy model, so SelfGraph uses its pattern-based extraction there; expect noisier names than in the news corpus, which was ingested with the spaCy tier.
- Article dates used for the date hop come from the copy read at startup; the publisher and mention edges are re-read on every request.
- Hackathon build: no auth, no multi-tenant isolation, one corpus.

## Who needs this, and would they pay

**Who.** Analysts who must say what several outlets reported about one company or person, and cite each claim. Three groups do this daily: adverse-media screening in bank KYC and compliance teams, due-diligence and corporate-intelligence firms, and communications teams tracking coverage.

**The pain.** Their question is rarely "find a passage like this". It is "what did outlet A report, what did outlet B report, and do they agree". Similarity search returns ten passages from whichever outlet wrote the most. On this benchmark vector RAG put every needed piece of evidence in front of the model 16% of the time. An analyst cannot sign off on an answer whose second source is missing.

**What they use now.** News archives and screening tools (Factiva, Nexis, Dow Jones Risk & Compliance, LSEG World-Check) and media monitoring (Meltwater, Cision). These are strong at finding articles and at alerts. Putting two outlets' accounts side by side and citing each claim is still analyst time. General AI search tools answer in prose but choose their own sources; an analyst cannot tell them "only what Reuters and the FT said, in October".

**The wedge.** One job: a cross-source question answered with each claim tied to a named publisher, article and passage, in the form a KYC file or a diligence memo needs. Trace and Connect cover the two follow-ups analysts ask next: "show me everything on this name, in order" and "what ties these two names together".

**Pricing we would test.** These are hypotheses, not validated prices.

| Plan | For | Price to test |
|---|---|---|
| Analyst | one seat, shared corpus of licensed open news | $99 per month |
| Team | 5 or more seats, the customer's own licensed feeds, exportable audit trail | $79 per seat per month plus ingestion by volume |
| Embedded | API for screening vendors that want cited cross-source answers in their own product | usage-based |

The measured LLM cost is $0.0006 per question, so the cost of a seat is ingestion and news licences, not answers.

**First customers.** Boutique due-diligence firms (5 to 50 analysts): they bill by the report, feel the cross-checking hours directly, and can buy without a year of procurement. Banks come later, through screening vendors.

**What is not proven.** No customer has seen this and nobody has paid. The built-in corpus is 609 English articles from late 2023, and the bring-your-own mode takes pasted text, not feeds. A real deployment needs licensed feeds, entity resolution across millions of articles (SelfGraph's regex tier already splits "Sam Altman" and "Sam Altman's" into two entities), and review by people who do this work.

## Layout

```
benchmark/            start here to reproduce: run.sh, check.py, reported.json, README
elenchos/data.py      loading, passages, gold evidence, frozen split
elenchos/ingest.py    SelfGraph -> HydraDB
elenchos/graph.py     edges read from HydraDB, question plan, entity lookups
elenchos/systems.py   vector, BM25, hybrid, graph; metrics
elenchos/evalrun.py   make eval (retrieval)
elenchos/answer.py    make eval (answers, cost, latency)
elenchos/app.py       the web app (ask, trace, connect, your own articles); app.html is its page (deploy/Dockerfile, render.yaml)
elenchos/ask.py       make ask
elenchos/site.py      make site (static results explorer)
results/              output of the run linked above (RUN.txt says which file came from which run)
tests/                synthetic corpus, end to end on SelfGraph's embedded store
```

MultiHop-RAG is by Yixuan Tang and Yi Yang (ODC-BY). Code is MIT.
