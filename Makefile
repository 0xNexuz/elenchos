SHELL := /bin/bash
# Pinned to the image every published number was produced with.
HYDRADB_IMAGE ?= ghcr.io/hydra-db/hydradb@sha256:6edb164cfe06015443bbc67003c68ee5e04e42b2d4f088779867ff1654b9bc0b
PY ?= python

.PHONY: install hydradb hydradb-down test ingest eval answers retrieval site ask baselines

install:
	$(PY) -m pip install -q -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu
	$(PY) -m pip install -q starlette uvicorn httpx   # the web app and its tests
	$(PY) -m spacy download en_core_web_sm -q || true

# Single local HydraDB node, per the HydraDB README. Data persists in .hydradb/store.
hydradb:
	@mkdir -p .hydradb/store
	@[ -f .hydradb/auth-token ] || (head -c 24 /dev/urandom | base64 | tr -d '\n' > .hydradb/auth-token && chmod 600 .hydradb/auth-token)
	@if [ "$$(uname)" = "Linux" ]; then sudo chown -R 10001:10001 .hydradb/store; sudo chown 10001:10001 .hydradb/auth-token; sudo chmod 644 .hydradb/auth-token; fi
	@docker rm -f hydradb >/dev/null 2>&1 || true
	docker run -d --name hydradb \
	  -p 127.0.0.1:7687:7687 -p 127.0.0.1:8443:8443 -p 127.0.0.1:9090:9090 \
	  -v "$$PWD/.hydradb/store:/data" -v "$$PWD/.hydradb/auth-token:/run/secrets/auth-token:ro" \
	  -e CLOUD_PROVIDER=local -e LOCAL_PATH=/data -e GRAPH_NAMESPACE=default -e GRAPH_ID=default \
	  -e GRAPH_CELL_ID=cell-0 -e GRAPH_CELLS=cell-0 -e GRAPH_NODE_ID=node-0 \
	  -e GRAPH_ADVERTISED_BOLT_ADDR=127.0.0.1:7687 -e GRAPH_BOLT_NODE_ADDRESSES=node-0=127.0.0.1:7687 \
	  -e GRAPH_AUTH_TOKEN_FILE=/run/secrets/auth-token -e GRAPH_ALLOW_PLAINTEXT=true -e GRAPH_WAL_FLUSH_INTERVAL_MS=1 \
	  $(HYDRADB_IMAGE)
	@for i in $$(seq 1 60); do curl -fsS http://127.0.0.1:9090/readyz >/dev/null 2>&1 && echo "HydraDB ready" && exit 0; sleep 1; done; docker logs hydradb | tail -30; exit 1

hydradb-down:
	docker rm -f hydradb

test:
	ELENCHOS_STORE=kuzu $(PY) -m pytest -q tests

# Optional: ingest on its own (make eval does it too, and skips it when the graph is already complete).
ingest:
	HYDRADB_TOKEN_FILE=.hydradb/auth-token $(PY) -m elenchos.ingest

# Answer accuracy, cost and latency on the held-out split. Needs ANTHROPIC_API_KEY (the reported run) or OPENROUTER_API_KEY. Run after make retrieval.
answers:
	$(PY) -m elenchos.answer --out results

# Reruns every number: ingest into HydraDB through SelfGraph, tune on the tuning split, report retrieval on the
# held-out split, then answer accuracy, cost and latency per question. The answer stage needs ANTHROPIC_API_KEY (or OPENROUTER_API_KEY).
eval:
	HYDRADB_TOKEN_FILE=.hydradb/auth-token $(PY) -m elenchos.evalrun --out results
	@if [ -n "$$ANTHROPIC_API_KEY$$OPENROUTER_API_KEY" ]; then $(PY) -m elenchos.answer --out results; \
	else echo "No ANTHROPIC_API_KEY or OPENROUTER_API_KEY is set: retrieval numbers were rerun, answer accuracy/cost/latency were NOT. Set the key and run make eval again."; exit 1; fi

# Retrieval numbers only (no LLM, no key needed).
retrieval:
	HYDRADB_TOKEN_FILE=.hydradb/auth-token $(PY) -m elenchos.evalrun --out results

# Static explorer of the held-out results (every answer, path and passage is real run output).
site:
	$(PY) -m elenchos.site --results results --out site

# Ask the live graph one question: make ask Q="Which company ... according to TechCrunch ... and The Verge?"
ask:
	HYDRADB_TOKEN_FILE=.hydradb/auth-token $(PY) -m elenchos.ask "$(Q)"

# Two more baselines through the same answer stage (same model, prompt and scorer): hybrid vector+BM25, and vector RAG
# given the same publisher and date filter. Writes results_extra/; does not touch results/. About $0.60 of LLM calls.
baselines:
	ELENCHOS_CONTEXT_SYSTEMS="hybrid_rag,vector_rag+publisher_filter,graph" HYDRADB_TOKEN_FILE=.hydradb/auth-token $(PY) -m elenchos.evalrun --out results_extra
	$(PY) -m elenchos.answer --out results_extra --systems "hybrid_rag,vector_rag+publisher_filter" --name answers_extra
