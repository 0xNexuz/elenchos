#!/usr/bin/env bash
# Developer probe: facts needed to host HydraDB + the app in one small container.
set -u
I=$(docker inspect hydradb --format '{{.Image}}')
docker image inspect "$I" --format 'entrypoint={{.Config.Entrypoint}} cmd={{.Config.Cmd}} user={{.Config.User}} workdir={{.Config.WorkingDir}} size={{.Size}}'
docker image inspect "$I" --format '{{range .Config.Env}}{{println .}}{{end}}'
docker exec hydradb sh -c 'head -3 /etc/os-release; which sh ldd python3; ls -la /usr/local/bin' || echo "no shell in image"
docker export hydradb | tar -tvf - 2>/dev/null | grep -E "graph-node|hydradb|lib.*\.so" | awk '{print $3, $6}' | head -60
docker stats --no-stream --format 'idle: mem={{.MemUsage}} cpu={{.CPUPerc}}' hydradb
HYDRADB_TOKEN_FILE=.hydradb/auth-token python - <<'PY'
import time, sys
sys.path.insert(0, ".")
from elenchos.ingest import open_graph, publisher_id, article_id
g = open_graph(); t = time.time(); n = 0
r = g.neighbors(publisher_id("TechCrunch"), depth=1, direction="out", types=["PUBLISHED"], limit=1000)
print("techcrunch articles", len(r.neighbors), "props", getattr(r.neighbors[0].entity, "properties", None))
for i in range(609):
    n += len(g.neighbors(article_id(i), depth=1, direction="out", types=["MENTIONS"], limit=1000).neighbors)
print("mention edges", n, "in", round(time.time() - t, 1), "s"); g.close()
PY
docker stats --no-stream --format 'after load: mem={{.MemUsage}} cpu={{.CPUPerc}}' hydradb
