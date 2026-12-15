#!/usr/bin/env bash
# Vérifie depuis le réseau aiops que chaque brique répond.
set -euo pipefail

run() { docker run --rm --network aiops curlimages/curl:8.11.1 -fsS --max-time 10 "$@"; }
ok()  { printf '  \033[32mOK\033[0m   %s\n' "$1"; }
ko()  { printf '  \033[31mKO\033[0m   %s\n' "$1"; FAILED=1; }
FAILED=0
set -a; [ -f .env ] && . ./.env; set +a

echo "Smoke test de la stack aiops"
run http://prometheus:9090/-/ready >/dev/null && ok "Prometheus prêt" || ko "Prometheus"
run http://loki:3100/ready >/dev/null && ok "Loki prêt" || ko "Loki (peut prendre ~30 s au démarrage)"
run http://demo-app:8000/health >/dev/null && ok "demo-app répond" || ko "demo-app"
run http://demo-app:8000/metrics | grep -q demo_http_requests_total && ok "demo-app expose ses métriques" || ko "métriques demo-app"
run http://llm-gateway:8080/health >/dev/null && ok "passerelle LLM répond" || ko "llm-gateway"
up=$(run 'http://prometheus:9090/api/v1/query?query=up' | grep -o '"value":\[[^]]*\]' | wc -l)
[ "$up" -ge 3 ] && ok "Prometheus scrape $up cibles" || ko "cibles Prometheus ($up)"
docker compose exec -T postgres psql -U "${POSTGRES_USER:-aiops}" -d aiops -tAc \
  "select count(*) from information_schema.tables where table_schema in ('aiops','qa')" \
  | grep -q '^6$' && ok "Postgres : 6 tables aiops/qa" || ko "schéma Postgres"
if docker inspect n8n >/dev/null 2>&1; then
  docker inspect n8n --format '{{json .NetworkSettings.Networks}}' | grep -q '"aiops"' \
    && ok "n8n branché sur le réseau aiops" || ko "n8n pas sur le réseau aiops (make connect-n8n)"
fi
exit $FAILED
