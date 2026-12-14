# Elenchos

**Cross-examine the news.** Ask what different publishers reported about the same thing; get an answer that shows which publishers it came from, which articles, and which passages.

Built for *Prove It: the HydraDB Hackathon* (news and intel track). The graph lives in [HydraDB](https://github.com/hydra-db/hydradb); [SelfGraph](https://github.com/hydra-db/selfgraph) turns the article text into that graph.

- Results explorer (held-out questions, graph and vector RAG side by side; a record of one run, not a live app): https://0xnexuz.github.io/elenchos/
- Retrieval numbers: [eval run 49179424338](https://github.com/0xNexuz/elenchos/actions/runs/49179424338) (current pipeline)
- Answer numbers: [eval run 49175726059](https://github.com/0xNexuz/elenchos/actions/runs/49175726059) (earlier pipeline; see "Status of the answer numbers")

## Result

Benchmark: [MultiHop-RAG](https://github.com/yixuantt/MultiHop-RAG) (609 news articles, 2,556 multi-hop questions with gold answers and gold evidence). Every system ranks the same 5,727 passages and gets the same top-10 budget. Numbers are on the 511 held-out questions (453 of them have evidence).

### Retrieval (current pipeline, `results/retrieval.json`)

| System | All evidence in top 10 | Evidence recall@10 | MAP@10 |
|---|---|---|---|
| Vector RAG (bge-small, passages with metadata) | 15.9% | 44.3% | 0.223 |
| Vector RAG + the same publisher and date filter | 29.4% | 57.1% | 0.298 |
| Hybrid (vector + BM25) | 28.3% | 57.4% | 0.340 |
| BM25 keyword search | 33.3% | 61.9% | 0.392 |
| **Elenchos (graph plan over HydraDB edges)** | **43.0%** | **71.3%** | **0.473** |

By question type, all evidence in top 10: inference 21.6%, comparison 63.7%, temporal 43.5% (vector RAG: 6.6%, 21.6%, 20.9%).

Retrieval latency per question on the CI runner: 16.1 ms to embed the question for vector RAG; 0.4 ms for the graph system's plan and BM25 scoring. The graph edges are read from HydraDB once at startup (27 s).

### Answers (earlier pipeline, `results/answers.json`)

Same LLM (`deepseek/deepseek-v4-flash-0731` via OpenRouter, temperature 0), same prompt, same ten-passage budget.

| System | Answer accuracy | LLM cost / question | LLM latency / question |
|---|---|---|---|
| Vector RAG | 48.3% | $0.00034 | 1.97 s |
| BM25 keyword search | 58.9% | $0.00037 | 1.88 s |
| Elenchos | 66.3% | $0.00034 | 1.88 s |

### Status of the answer numbers

These three accuracy figures are understated and out of date, and should be read as provisional:

- **About a quarter of the answers in that run were blank** (graph 127 of 511, BM25 133, vector 128) and were scored wrong. The model spent its 400-token budget on reasoning and returned nothing. On the 255 questions where all three systems answered, accuracy was 92.5% (Elenchos), 87.8% (BM25) and 75.3% (vector RAG).
- The fix is in the code (larger budget, retry on an empty reply, blanks counted and reported). A 30-question check after the fix had no blanks.
- **The full rerun did not finish.** The OpenRouter account ran out of credit partway through; only vector RAG completed (59.5%, with 28 failed calls). The answer stage now refuses to write results when calls fail.
- That run also predates the publication-date hop, so the Elenchos row was produced with weaker retrieval (40.4% all-evidence) than the retrieval table above.

## Read these before trusting the tables

- **A metadata filter gets a vector index part of the way.** Vector RAG with the same publisher and date filter goes from 15.9% to 29.4%. It still trails plain BM25. The remaining gap to 43.0% is BM25 scoring plus splitting the question at each publisher.
- **The edges that matter are simple.** `Publisher -PUBLISHED-> Article` and the article's publication date. They are written to HydraDB through `SelfGraph.insert.facts` from the corpus metadata; SelfGraph did not extract them from text. Ranking uses the article sets read back from HydraDB, so the system cannot run without the graph, but a table keyed by publisher would return the same sets.
- **SelfGraph's text extraction does not drive ranking.** It produced 29,444 entities and 6,534 relations between them (spaCy tier), plus our 55,820 `Article -MENTIONS-> Entity` links. We tried four ways to use them for retrieval (entity boost, cross-publisher bridging, shared-entity join, seeded entity search). Each made tuning-split retrieval worse, so they are off. The entities are used only to list what the retrieved articles have in common.
- **MultiHop-RAG has no official test split.** See the next section.
- **Answer scoring is string matching**, as in the benchmark paper: yes/no must match, other answers must contain the gold string.
- **No reranker baseline** was run.

## The held-out split

The benchmark ships as one file, so the split was frozen before any tuning: a question is held out when `sha256(question) % 5 == 0` (511 of 2,556). The rule is in `elenchos/data.py` from the first pipeline commit, a unit test pins it, and every run prints the split fingerprint (`6cd528478a0cb3c6…`). The one tuned parameter (`lam`, the weight of the whole question next to the publisher's clause) is chosen on the other 2,045 questions inside `make eval`, then applied to the held-out set. Design choices were explored offline on the tuning questions only. The held-out retrieval numbers have been printed by several CI runs as the pipeline changed, so they are not a single blind evaluation.

## How it works

1. **Ingest.** Each article goes through `SelfGraph.insert.text` (spaCy extraction, no LLM), which writes entities and relations to HydraDB. `SelfGraph.insert.facts` adds `Publisher -PUBLISHED-> Article` (with the publication date on the article) and `Article -MENTIONS-> Entity`.
2. **Read the graph.** At startup the pipeline reads each publisher's `PUBLISHED` neighbours and each article's `MENTIONS` neighbours from HydraDB with SelfGraph's `neighbors` call.
3. **Plan.** A question is split at each publisher it names into steps: publisher, the clause that follows it, and that publisher's articles from the graph, narrowed to a publication date when the clause states one.
4. **Rank.** For each step, only passages of those articles are ranked, by BM25 on the clause backed off to the whole question. Steps are interleaved to fill ten passages.
5. **Answer.** The LLM answers from those ten passages. The output lists the steps taken, the entities the retrieved articles share, and every source with its URL.

## Reproduce

Needs Docker, Python 3.11 and an OpenRouter key.

```bash
make install          # Python deps and the spaCy model
make test             # unit tests on a synthetic corpus, embedded store
make hydradb          # single HydraDB node in Docker, data in .hydradb/
OPENROUTER_API_KEY=... make eval   # ingest -> tune -> held-out retrieval -> answer accuracy, cost, latency
make retrieval        # the retrieval numbers only (no key, no LLM)
make site             # the static explorer in site/
make ask Q="Which company, according to TechCrunch and The Verge, ...?"
```

`make eval` downloads MultiHop-RAG from Hugging Face. On a GitHub Actions runner a cold run takes over an hour: 46 minutes of that is ingest into HydraDB ([cold run 49163921768](https://github.com/0xNexuz/elenchos/actions/runs/49163921768)), about 12 minutes is embedding passages for the vector baseline. A second run skips ingest (the graph carries a completion marker). The CI runs linked above restored the ingested HydraDB store and the embeddings from cache. The answer stage costs roughly $0.60 in OpenRouter credit per full run.

HydraDB image, pinned in the Makefile: `ghcr.io/hydra-db/hydradb@sha256:6edb164cfe06015443bbc67003c68ee5e04e42b2d4f088779867ff1654b9bc0b`. SelfGraph 0.3.0.

## Limits

- Ingest into HydraDB slows as the graph grows (about 0.5 s per article at the start, 8 s by article 480). The same ingest on SelfGraph's embedded store takes under ten minutes.
- `SelfGraph.export_facts` took 44 minutes on HydraDB at this size, and per-question `search` calls were too slow for 2,556 questions. The pipeline reads edges with typed `neighbors` calls instead (27 s for the whole graph).
- Design exploration used a copy of the graph built on SelfGraph's embedded store, not the HydraDB copy. The reported runs use HydraDB.
- 36 of the 511 held-out questions name no publisher in the corpus; for those the system is plain BM25.
- There is no hosted live app. The explorer is static and shows real run output; live questions run locally with `make ask`.
- Hackathon build: no auth, no multi-tenant isolation, one corpus.

## Who needs this, and would they pay

**Who.** Analysts whose job is to check what several outlets said about one company or person and to cite each claim: adverse-media screening in bank KYC teams, due-diligence and corporate-intelligence firms, and communications teams tracking coverage.

**The pain.** Their question is rarely "find a passage like this". It is "what did outlet A report, what did outlet B report, and do they agree". Similarity search returns ten passages from whichever outlet wrote the most. On this benchmark vector RAG put every needed piece of evidence in front of the model 16% of the time. An analyst cannot sign off on an answer whose second source is missing.

**Why they would pay.** These teams already buy news archives and monitoring tools and already bill analyst hours for cross-checking. The product is the layer that answers a cross-source question with each claim tied to a named publisher, article and passage, which is the form their reports and audit files need. Pricing would be per analyst seat with the customer's own news licences plugged in.

**What is not proven.** No customer has seen this. The benchmark corpus is 609 English articles from late 2023; a real deployment means licensed feeds, entity resolution across millions of articles, and review by people who do this work.

## Layout

```
elenchos/data.py      loading, passages, gold evidence, frozen split
elenchos/ingest.py    SelfGraph -> HydraDB
elenchos/graph.py     edges read from HydraDB, question plan, shared entities
elenchos/systems.py   vector, BM25, hybrid, graph; metrics
elenchos/evalrun.py   make eval
elenchos/answer.py    make answers
elenchos/ask.py       make ask
elenchos/site.py      make site
results/              outputs of the runs linked above (RUN.txt says which file came from which run)
```

MultiHop-RAG is by Yixuan Tang and Yi Yang (ODC-BY). Code is MIT.
