# One container: HydraDB (graph-node) holding the ingested graph, plus the Elenchos web app that queries it.
FROM ghcr.io/hydra-db/hydradb@sha256:6edb164cfe06015443bbc67003c68ee5e04e42b2d4f088779867ff1654b9bc0b
USER root
RUN apt-get update && apt-get install -y --no-install-recommends python3 python3-venv curl ca-certificates && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir "selfgraph==0.3.0" "neo4j>=5" numpy scipy scikit-learn starlette uvicorn
# The graph SelfGraph wrote to HydraDB during `make eval` (ingest of all 609 articles), and the article text.
ARG DATA_RELEASE=https://github.com/0xNexuz/elenchos/releases/download/data-v1
RUN mkdir -p /srv/hydradb /srv/data && curl -fsSL "$DATA_RELEASE/store.tar.gz" | tar -xz -C /srv/hydradb \
 && curl -fsSL "$DATA_RELEASE/appdata.tar.gz" | tar -xz -C /srv/data && chown -R 10001:10001 /srv
COPY elenchos /srv/app/elenchos
COPY deploy/start.sh /srv/app/start.sh
RUN chmod +x /srv/app/start.sh && chown -R 10001:10001 /srv/app
USER 10001:10001
WORKDIR /srv/app
ENV ELENCHOS_DATA=/srv/data HYDRADB_TOKEN_FILE=/srv/hydradb/auth-token PYTHONUNBUFFERED=1 PORT=10000
EXPOSE 10000
ENTRYPOINT ["/srv/app/start.sh"]
