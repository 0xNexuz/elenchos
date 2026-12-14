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
