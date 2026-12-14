#!/usr/bin/env bash
# Developer helper: boot the deploy image under 512 MB and exercise it once.
set -uo pipefail
docker run -d --name app --memory=512m --memory-swap=512m -p 10000:10000 elenchos-app
for i in $(seq 1 90); do
  h=$(curl -s http://127.0.0.1:10000/health || true)
  echo "$h" | grep -q '"ready":true' && break
  sleep 2
done
echo "health: $h"
docker stats --no-stream --format 'after boot: mem={{.MemUsage}}' app
Q='Which company, featured in a TechCrunch article for reducing its workforce and depicted as an underdog competing against Apple according to The Verge, is it?'
curl -s -X POST http://127.0.0.1:10000/api/ask -H 'Content-Type: application/json' -d "{\"question\": \"$Q\"}" | python3 -c "import json,sys; d=json.load(sys.stdin); print({k: d.get(k) for k in ('path','graph_ms','retrieval_ms','note','error')}); print([e['name'] for e in d.get('shared_entities', [])]); print([s['source']+' | '+s['title'][:50] for s in d.get('sources', [])])"
for n in 1 2 3 4 5 6; do curl -s -o /dev/null -X POST http://127.0.0.1:10000/api/ask -H 'Content-Type: application/json' -d "{\"question\": \"What did Fortune and The Verge report about Sam Altman and OpenAI number $n?\"}"; done
docker stats --no-stream --format 'after 7 questions: mem={{.MemUsage}}' app
docker inspect app --format 'oom_killed={{.State.OOMKilled}} running={{.State.Running}}'
docker logs app 2>&1 | grep -v AllVertexScan | tail -15
