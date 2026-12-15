#!/usr/bin/env bash
# Importe dans le conteneur n8n existant les credentials et les workflows du dépôt,
# puis publie les workflows. Relançable : les id sont fixes, un nouvel import
# remplace la version précédente.
#
# Usage : ./scripts/n8n-bootstrap.sh   (lit .env ; conteneur n8n nommé "n8n" par défaut)
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; [ -f .env ] && . ./.env; set +a

N8N_CONTAINER="${N8N_CONTAINER:-n8n}"
: "${AIOPS_WEBHOOK_TOKEN:?définir AIOPS_WEBHOOK_TOKEN dans .env}"
: "${LLM_BASE_URL:?définir LLM_BASE_URL dans .env}"
LLM_API_KEY="${LLM_API_KEY:-anonymous}"

python3 sut/n8n/build.py --check

tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
python3 - "$tmp/credentials.json" <<PY
import json, os, sys
creds = [
  {"id": "aiopsOvhLlm00001", "name": "OVH AI Endpoints (Mistral)", "type": "openAiApi",
   "data": {"apiKey": os.environ["LLM_API_KEY"] if os.environ.get("LLM_API_KEY") else "anonymous",
            "url": os.environ["LLM_BASE_URL"]}},
  {"id": "aiopsWebhookAuth", "name": "AIOps webhook token", "type": "httpHeaderAuth",
   "data": {"name": "X-AIOPS-Token", "value": os.environ["AIOPS_WEBHOOK_TOKEN"]}},
]
json.dump(creds, open(sys.argv[1], "w"))
PY

docker exec "$N8N_CONTAINER" mkdir -p /tmp/aiops
docker cp "$tmp/credentials.json" "$N8N_CONTAINER":/tmp/aiops/credentials.json
docker cp sut/n8n/workflows/. "$N8N_CONTAINER":/tmp/aiops/workflows

echo "Import des credentials…"
docker exec "$N8N_CONTAINER" n8n import:credentials --input=/tmp/aiops/credentials.json
echo "Import des workflows…"
docker exec "$N8N_CONTAINER" n8n import:workflow --separate --input=/tmp/aiops/workflows
for id in aiopsMonitor0001 aiopsLogsAgent01 aiopsOrchestr001 aiopsTestHarn001; do
  docker exec "$N8N_CONTAINER" n8n publish:workflow --id="$id"
done
docker exec -u root "$N8N_CONTAINER" rm -rf /tmp/aiops   # supprime la copie des secrets
echo "Terminé. Webhooks (en-tête X-AIOPS-Token) :"
echo "  POST <url-n8n>/webhook/aiops/ask             orchestrateur"
echo "  POST <url-n8n>/webhook/aiops/test/monitoring sous-agent monitoring seul (tests)"
echo "  POST <url-n8n>/webhook/aiops/test/logs       sous-agent logs seul (tests)"
