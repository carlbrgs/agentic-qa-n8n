#!/usr/bin/env bash
# Lance l'évaluation (eval/run_eval.py) dans un conteneur sur le réseau « aiops ».
# Usage : scripts/run-eval.sh [--only id1,id2] [--category outage] [--trigger pr]
#         EVAL_MODULE=eval.rejudge scripts/run-eval.sh   (re-note la dernière campagne)
# Rapports : reports/eval/ (summary.md, results.json, junit-eval.xml).
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/load-env.sh
mkdir -p reports
GIT_SHA=${GIT_SHA:-$(git rev-parse --short HEAD 2>/dev/null || true)}   # la CI passe le commit de la PR
export GIT_SHA

# shellcheck disable=SC2086
docker run --rm --network aiops ${RUN_TESTS_DOCKER_ARGS:-} \
  -v "$PWD":/work -w /work \
  -v aiops-pip-cache:/root/.cache/pip \
  -e AIOPS_WEBHOOK_TOKEN -e CHAOS_TOKEN -e N8N_URL -e AGENT_TIMEOUT_S -e LLM_MODEL -e GIT_SHA \
  -e JUDGE_BASE_URL -e JUDGE_MODEL -e JUDGE_API_KEY -e N8N_API_KEY -e EVAL_MODULE \
  -e POSTGRES_USER -e POSTGRES_PASSWORD \
  python:3.13-alpine sh -c '
    pip install -q --root-user-action=ignore -r requirements-dev.txt &&
    python -m "${EVAL_MODULE:-eval.run_eval}" "$@"
  ' eval "$@"
