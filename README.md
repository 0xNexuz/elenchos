# Elenchos

**Cross-examine the news.** Ask what different publishers reported about the same thing; get an answer that shows which publishers it came from, which articles, and which passages.

Built for *Prove It: the HydraDB Hackathon* (news and intel track). The graph lives in [HydraDB](https://github.com/hydra-db/hydradb); [SelfGraph](https://github.com/hydra-db/selfgraph) turns the article text into that graph.

- Results explorer (all 511 held-out questions, both systems side by side): https://0xnexuz.github.io/elenchos/
- The run that produced every number below: [eval run 49175726059](https://github.com/0xNexuz/elenchos/actions/runs/49175726059)

## Result

Benchmark: [MultiHop-RAG](https://github.com/yixuantt/MultiHop-RAG) (609 news articles, 2,556 multi-hop questions with gold answers and gold evidence). Same corpus, same 5,727 passages, same LLM (`deepseek/deepseek-v4-flash-0731` via OpenRouter, temperature 0), same prompt and the same top-10 passage budget for every system. Numbers are on the 511 held-out questions.

| System | Answer accuracy | All evidence in top 10 | Evidence recall@10 | LLM cost / question | LLM latency / question |
|---|---|---|---|---|---|
| Vector RAG (bge-small, passages with metadata) | 48.3% | 15.9% | 44.3% | $0.00034 | 1.97 s |
| BM25 keyword search | 58.9% | 33.3% | 61.9% | $0.00037 | 1.88 s |
| **Elenchos (graph on HydraDB)** | **66.3%** | **40.4%** | **68.9%** | $0.00034 | 1.88 s |

Answer accuracy by question type:

| Type | n | Vector RAG | BM25 | Elenchos |
|---|---|---|---|---|
| Inference | 167 | 65.9% | 73.7% | 82.6% |
| Comparison | 171 | 31.6% | 48.0% | 57.3% |
| Temporal | 115 | 25.2% | 36.5% | 43.5% |
| Null (no answer in corpus) | 58 | 93.1% | 93.1% | 91.4% |

Retrieval adds under 1 ms per question for the graph system (BM25 scoring plus the plan; the graph edges are read once at startup, 36 s). Embedding a question for vector RAG took 21.7 ms on the CI runner.

Evidence metrics are over the 453 held-out questions that have evidence; answer accuracy is over all 511.

## Read these before trusting the table

- **The margin over the rule's baseline is 18 points of answer accuracy; over keyword search it is 7.** Vector RAG is the weakest system here. We report BM25 and hybrid so nobody has to discover that themselves. Hybrid retrieval is in `results/retrieval.json` (28.3% all-evidence).
- **The gain comes from one kind of edge.** Questions name their publishers. The graph plan splits the question at each publisher, follows `Publisher -PUBLISHED-> Article`, and ranks only that publisher's passages against its part of the question. A vector store with metadata filters and the same question splitting could reproduce much of this.
- **SelfGraph's extracted entities do not drive ranking.** We tried three ways to use the `Article -MENTIONS-> Entity` edges for retrieval (entity boost, cross-publisher bridging, shared-entity join). Each one made tuning-split retrieval worse, so they are off. The entities are used to show how the retrieved articles connect. That is a real limit of this entry.
- **The LLM is not perfectly repeatable at temperature 0.** An earlier full run of the same code scored 64.0% (graph) and 46.6% (vector). Expect about two points of movement between runs; the ordering did not change.
- **MultiHop-RAG has no official test split.** See the next section for what we did instead.
- **Answer scoring is string matching**, as in the benchmark paper: yes/no must match, other answers must contain the gold string. It undercounts correct paraphrases for every system equally.

## The held-out split

The benchmark ships as one file, so the split was frozen before any tuning: a question is held out when `sha256(question) % 5 == 0` (511 of 2,556). The rule is in `elenchos/data.py` from the first pipeline commit, a unit test pins it, and every run prints the split fingerprint (`6cd528478a0cb3c6…`). The one tuned parameter (`lam`, the weight of the whole question next to the publisher's clause) is chosen on the other 2,045 questions inside `make eval`, then applied once to the held-out set.

## How it works

1. **Ingest.** Each article goes through `SelfGraph.insert.text` (spaCy extraction, no LLM). SelfGraph writes entities and relations to HydraDB. We add `Publisher -PUBLISHED-> Article` and `Article -MENTIONS-> Entity` facts through `SelfGraph.insert.facts`. Result: 30,102 entities, 62,911 relations.
2. **Plan.** A question such as "Which company, featured in a TechCrunch article for … and depicted as an underdog … according to The Verge …?" is split at each publisher it names into `(publisher, clause)` pairs.
3. **Traverse.** For each pair, follow `Publisher -PUBLISHED-> Article` in the graph read from HydraDB and rank that publisher's passages by BM25 on the clause, backed off to the whole question. Interleave across publishers to fill ten passages.
4. **Answer.** The LLM answers from those ten passages only. The output shows the path, the entities shared across the retrieved articles, and every source with its URL.

## Reproduce

Needs Docker, Python 3.11 and an OpenRouter key.

```bash
make install          # Python deps and the spaCy model
make test             # unit tests on a synthetic corpus, embedded store
make hydradb          # single HydraDB node in Docker, data in .hydradb/
make eval             # ingest -> tune on the tuning split -> held-out retrieval numbers
OPENROUTER_API_KEY=... make answers   # held-out answer accuracy, cost, latency (about $0.55)
make site             # the static explorer in site/
make ask Q="Which company, according to TechCrunch and The Verge, ...?"
```

`make eval` downloads MultiHop-RAG from Hugging Face. On a GitHub Actions runner a cold run takes about an hour: 46 minutes of that is ingest into HydraDB, 11 minutes is embedding passages for the vector baseline. A second run skips ingest (the graph carries a completion marker) and finishes in about ten minutes. CI does the same thing: `.github/workflows/eval.yml`.

HydraDB image used: `ghcr.io/hydra-db/hydradb@sha256:6edb164cfe06015443bbc67003c68ee5e04e42b2d4f088779867ff1654b9bc0b`. SelfGraph 0.3.0.

## Limits

- Ingest into HydraDB slows as the graph grows (about 0.5 s per article at the start, 8 s by article 480). The same ingest on SelfGraph's embedded store takes under ten minutes.
- `SelfGraph.export_facts` took 44 minutes on HydraDB at this size, and per-question `search` calls were too slow for 2,556 questions. The pipeline reads edges with typed `neighbors` calls instead (36 s for the whole graph).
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
results/              output of the run linked above
```

MultiHop-RAG is by Yixuan Tang and Yi Yang (ODC-BY). Code is MIT.
