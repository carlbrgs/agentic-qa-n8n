#!/usr/bin/env bash
# Monte le système testé complet sur une machine vierge (runner GitHub Actions) :
# écrit un .env jetable, démarre la stack avec un n8n neuf, importe les workflows.
#
# Usage : scripts/ci-stack.sh mock     faux LLM, sans quota ni secret
#         scripts/ci-stack.sh gemini   vrai LLM (GEMINI_API_KEY et GROQ_API_KEY requis)
set -euo pipefail
cd "$(dirname "$0")/.."
mode="${1:?mock ou gemini}"

if [ -f .env ] && ! grep -q '^# généré par ci-stack.sh' .env; then
  echo "Un .env existe déjà : ce script est réservé à une machine jetable." >&2
  exit 2
fi

{
  echo "# généré par ci-stack.sh"
  for key in POSTGRES_PASSWORD GRAFANA_ADMIN_PASSWORD CHAOS_TOKEN AIOPS_WEBHOOK_TOKEN APPROVER_PASSWORD; do
    echo "$key=$(openssl rand -hex 24)"
  done
  case "$mode" in
    mock)
      echo "LLM_UPSTREAM=http://mock-llm:9000"
      echo "LLM_MODEL=mock"
      echo "LLM_MIN_INTERVAL_S=0"
      echo "JUDGE_BASE_URL=http://mock-llm:9000/v1"
      echo "JUDGE_MODEL=mock"
      ;;
    gemini)
      : "${GEMINI_API_KEY:?secret GEMINI_API_KEY absent}" "${GROQ_API_KEY:?secret GROQ_API_KEY absent}"
      echo "LLM_UPSTREAM=https://generativelanguage.googleapis.com/v1beta/openai"
      echo "LLM_UPSTREAM_PATH_PREFIX="
      echo "LLM_UPSTREAM_AUTH=Bearer $GEMINI_API_KEY"
      echo "LLM_MODEL=gemini-3.5-flash-lite"
      echo "LLM_MIN_INTERVAL_S=${LLM_MIN_INTERVAL_S:-5}"
      echo "JUDGE_BASE_URL=https://api.groq.com/openai/v1"
      echo "JUDGE_MODEL=openai/gpt-oss-120b"
      echo "JUDGE_API_KEY=$GROQ_API_KEY"
      ;;
    *) echo "mode inconnu : $mode" >&2; exit 2 ;;
  esac
} > .env

compose() { docker compose -f docker-compose.yml -f docker-compose.ci.yml "$@"; }
services=(postgres prometheus node-exporter loki alloy llm-gateway demo-app action-proxy n8n)
[ "$mode" = mock ] && services+=(mock-llm)
compose up -d --build "${services[@]}"

n8n_ready() { docker exec n8n wget -qO- http://127.0.0.1:5678/healthz/readiness >/dev/null 2>&1; }
wait_for() {   # wait_for <description> <commande...>
  local what="$1"; shift
  for _ in $(seq 60); do
    "$@" && return 0
    [ "$(docker inspect -f '{{.State.Running}}' n8n)" = true ] || break   # n8n arrêté : inutile d'attendre
    sleep 2
  done
  echo "Pas prêt : $what" >&2; compose logs --tail=50 n8n >&2; exit 1
}
wait_for "n8n prêt" n8n_ready
./scripts/n8n-bootstrap.sh

. scripts/load-env.sh
demo_app_scraped() {
  docker exec n8n wget -qO- 'http://prometheus:9090/api/v1/query?query=up{job="demo-app"}' 2>/dev/null | grep -q ',"1"\]'
}
webhook_ready() {
  docker exec n8n wget -qO- --header "X-AIOPS-Token: $AIOPS_WEBHOOK_TOKEN" --header 'Content-Type: application/json' \
    --post-data '{"service":"demo-app","minutes":5,"filter":"all"}' \
    http://127.0.0.1:5678/webhook/aiops/test/logs 2>/dev/null | grep -q '"loki"'
}
wait_for "demo-app vu par Prometheus" demo_app_scraped
wait_for "sous-agent logs joignable" webhook_ready
echo "Système testé prêt (LLM : $mode)."
