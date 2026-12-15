#!/usr/bin/env bash
# Asks the deployed app two real questions and prints what came back.
# Waits for the app to wake first (the free tier sleeps), and exits non-zero when a check does not hold.
set -uo pipefail
URL="$1"
FAIL=0
bad() { echo "CHECK FAILED: $1"; FAIL=1; }
for i in $(seq 1 30); do
  H=$(curl -s -m 60 "$URL/health" || true)
  case "$H" in *'"ready":true'*) break ;; esac
  echo "waiting for the app to wake ($i): ${H:0:120}"; sleep 10
done
echo "$H"
case "$H" in *'"ready":true'*) ;; *) echo "CHECK FAILED: the app was not ready after 5 minutes"; exit 1 ;; esac
ask() {
  curl -s -m 120 -X POST "$URL/api/ask" -H 'Content-Type: application/json' -d "$(python3 -c 'import json,sys; print(json.dumps({"question": sys.argv[1]}))' "$1")" \
   | python3 -c "import json,sys; d=json.load(sys.stdin); print('Q:', d.get('question','')[:90]); print('ANSWER:', d.get('answer'), '| note:', d.get('note'), '| error:', d.get('error')); print('PATH:', [(p['publisher'], p['articles'], p['date']) for p in d.get('path', [])]); print('SHARED:', [e['name'] for e in d.get('shared_entities', [])]); print('SOURCES:', len(d.get('sources', [])), '| graph_ms', d.get('graph_ms'), '| llm_s', d.get('llm_seconds'), '| cost', d.get('cost_usd'), d.get('model')); sys.exit(0 if sys.argv[1].lower() in str(d.get('answer')).lower() and d.get('sources') else 1)" "$2" || bad "ask: expected '$2' in the answer, with sources"
}
ask "Who is the individual associated with the cryptocurrency exchange FTX who, according to TechCrunch and The Verge, faced a fraud trial?" "Bankman-Fried"
ask "Did the TechCrunch article published on October 1, 2023 and the Fortune article both discuss Sam Bankman-Fried?" "yes"
echo "--- trace a name"
curl -s -m 120 "$URL/api/entity?name=Sam%20Bankman-Fried" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('entity'), '| articles', d.get('articles'), '| publishers', d.get('publishers'), '| connected', [c['name'] for c in d.get('connected', [])][:6], '| graph_ms', d.get('graph_ms'), '| error', d.get('error')); sys.exit(0 if d.get('articles') else 1)" || bad "trace a name returned no articles"
echo "--- connect two names"
curl -s -m 120 "$URL/api/connect?a=Sam%20Altman&b=Microsoft" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('a'), d.get('b'), '| shared', d.get('shared_count'), [s['title'][:40] for s in d.get('shared', [])][:3], '| bridges', len(d.get('bridges', [])), '| graph_ms', d.get('graph_ms'), '| error', d.get('error')); sys.exit(0 if d.get('shared_count') else 1)" || bad "connect found no shared article for Sam Altman and Microsoft"
curl -s -m 120 "$URL/api/connect?a=Taylor%20Swift&b=Binance" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d.get('a'), d.get('b'), '| shared', d.get('shared_count'), '| bridges', [b['name'] for b in d.get('bridges', [])][:5], '| graph_ms', d.get('graph_ms'), '| error', d.get('error')); sys.exit(1 if d.get('error') else 0)" || bad "connect returned an error"
echo "--- page"
curl -s -m 60 "$URL/" | grep -o "<title>[^<]*</title>\|Trace a name\|Connect two names" | sort -u | tee /tmp/page.txt
[ "$(wc -l < /tmp/page.txt)" -ge 3 ] || bad "the page is missing its title or a tool tab"
echo "--- your own articles"
CASE=$(curl -s -m 180 -X POST "$URL/api/case" -H 'Content-Type: application/json' -d @scripts/sample_case.json)
echo "$CASE"
CID=$(echo "$CASE" | python3 -c "import json,sys; print(json.load(sys.stdin).get('case',''))")
[ -n "$CID" ] || bad "your own articles: no case file was built"
curl -s -m 120 "$URL/api/connect?case=$CID&a=Dana%20Whitlock&b=Marlow%20Capital" | python3 -c "import json,sys; d=json.load(sys.stdin); print('connect:', d.get('shared_count'), [s['title'][:40] for s in d.get('shared', [])], d.get('graph_ms'), d.get('error')); sys.exit(0 if d.get('shared_count') else 1)" || bad "case file: connect found nothing"
curl -s -m 120 "$URL/api/entity?case=$CID&name=Port%20Avel" | python3 -c "import json,sys; d=json.load(sys.stdin); print('trace:', d.get('articles'), d.get('publishers'), [c['name'] for c in d.get('connected', [])], d.get('graph_ms'), d.get('error')); sys.exit(0 if d.get('articles') else 1)" || bad "case file: trace found nothing"
curl -s -m 120 -X POST "$URL/api/ask" -H 'Content-Type: application/json' -d "{\"case\":\"$CID\",\"question\":\"According to Harbor Ledger and The Quay Report, why did Tomas Reyes step down as chief executive of Kestrel Freight?\"}" | python3 -c "import json,sys; d=json.load(sys.stdin); print('ask:', d.get('answer'), '|', [(p['publisher'], p['articles']) for p in d.get('path', [])], '| sources', len(d.get('sources', [])), d.get('note'), d.get('error')); sys.exit(0 if d.get('answer') and d.get('sources') else 1)" || bad "case file: ask gave no answer"
curl -s -m 60 "$URL/health"; echo
[ "$FAIL" = 0 ] && echo "ALL CHECKS PASSED" || { echo "SOME CHECKS FAILED"; exit 1; }
