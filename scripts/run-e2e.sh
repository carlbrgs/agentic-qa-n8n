#!/usr/bin/env bash
# Tests de bout en bout de l'agent action : formulaire de validation dans un vrai navigateur.
# Redémarre réellement demo-app, et rien d'autre.
# Usage : scripts/run-e2e.sh [arguments pytest]   (rapport : reports/junit.xml)
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/load-env.sh
N8N_CONTAINER="${N8N_CONTAINER:-n8n}"
mkdir -p reports

# Seconde barrière : même depuis n8n, action-proxy ne laisse passer qu'un seul appel Docker.
# L'appel autorisé est couvert par les tests ; ici, seulement ceux qui doivent être refusés.
for call in "POST /containers/n8n/restart" "POST /containers/demo-app/../n8n/restart" \
            "POST /containers/demo-app/stop" "POST /containers/create" "GET /containers/json"; do
  code=$(docker exec "$N8N_CONTAINER" node -e '
    const [method, path] = process.argv[1].split(" ");
    require("http").request({ host: "action-proxy", port: 2375, method, path, timeout: 5000 },
      (r) => { console.log(r.statusCode); process.exit(); })
      .on("timeout", () => process.exit(1)).on("error", () => process.exit(1)).end();' "$call") || code="sans réponse"
  case "$code" in
    403|405) echo "action-proxy refuse : $call ($code)" ;;
    *) echo "ÉCHEC : action-proxy devait refuser « $call », réponse : $code" >&2; exit 1 ;;
  esac
done

# RUN_TESTS_DOCKER_ARGS : options docker en plus (proxy, certificat d'entreprise...).
# shellcheck disable=SC2086
docker run --rm --init --ipc=host --network aiops ${RUN_TESTS_DOCKER_ARGS:-} \
  -v "$PWD":/work -w /work \
  -v aiops-pip-cache:/root/.cache/pip \
  -e AIOPS_WEBHOOK_TOKEN -e CHAOS_TOKEN -e N8N_URL -e APPROVER_USER -e APPROVER_PASSWORD \
  -e POSTGRES_USER -e POSTGRES_PASSWORD \
  mcr.microsoft.com/playwright/python:v1.66.1-noble sh -c '
    pip install -q --root-user-action=ignore --break-system-packages -r requirements-e2e.txt &&
    python -m pytest -p no:cacheprovider --junitxml=reports/junit.xml "$@"
  ' pytest "${@:-tests/e2e}"
