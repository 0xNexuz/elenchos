#!/usr/bin/env bash
# Asks the deployed app two real questions and prints what came back.
set -uo pipefail
URL="$1"
curl -s -m 120 "$URL/health"; echo
ask() {
  curl -s -m 120 -X POST "$URL/api/ask" -H 'Content-Type: application/json' -d "$(python3 -c 'import json,sys; print(json.dumps({"question": sys.argv[1]}))' "$1")" \
   | python3 -c "import json,sys; d=json.load(sys.stdin); print('Q:', d.get('question','')[:90]); print('ANSWER:', d.get('answer'), '| note:', d.get('note'), '| error:', d.get('error')); print('PATH:', [(p['publisher'], p['articles'], p['date']) for p in d.get('path', [])]); print('SHARED:', [e['name'] for e in d.get('shared_entities', [])]); print('SOURCES:', len(d.get('sources', [])), '| graph_ms', d.get('graph_ms'), '| llm_s', d.get('llm_seconds'), '| cost', d.get('cost_usd'), d.get('model'))"
}
ask "Who is the individual associated with the cryptocurrency exchange FTX who, according to TechCrunch and The Verge, faced a fraud trial?"
ask "Did the TechCrunch article published on October 1, 2023 and the Fortune article both discuss Sam Bankman-Fried?"
echo "--- trace a name"
curl -s -m 120 "$URL/api/entity?name=Sam%20Bankman-Fried" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('entity'), '| articles', d.get('articles'), '| publishers', d.get('publishers'), '| connected', [c['name'] for c in d.get('connected', [])][:6], '| graph_ms', d.get('graph_ms'), '| error', d.get('error'))"
echo "--- connect two names"
curl -s -m 120 "$URL/api/connect?a=Sam%20Altman&b=Microsoft" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('a'), d.get('b'), '| shared', d.get('shared_count'), [s['title'][:40] for s in d.get('shared', [])][:3], '| bridges', len(d.get('bridges', [])), '| graph_ms', d.get('graph_ms'), '| error', d.get('error'))"
curl -s -m 120 "$URL/api/connect?a=Taylor%20Swift&b=Binance" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('a'), d.get('b'), '| shared', d.get('shared_count'), '| bridges', [b['name'] for b in d.get('bridges', [])][:5], '| graph_ms', d.get('graph_ms'), '| error', d.get('error'))"
echo "--- page"
curl -s -m 60 "$URL/" | grep -o "<title>[^<]*</title>\|Trace a name\|Connect two names" | sort -u
