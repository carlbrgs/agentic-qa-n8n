#!/usr/bin/env bash
# Lance pytest dans un conteneur branché sur le réseau « aiops », pour joindre
# n8n, Prometheus et demo-app par leur nom sans rien installer sur le VPS.
# Usage : scripts/run-tests.sh [arguments pytest]   (rapport : reports/junit.xml)
set -euo pipefail
cd "$(dirname "$0")/.."
. scripts/load-env.sh
mkdir -p reports

# RUN_TESTS_DOCKER_ARGS : options docker en plus (proxy, certificat d'entreprise...).
# shellcheck disable=SC2086
docker run --rm --network aiops ${RUN_TESTS_DOCKER_ARGS:-} \
  -v "$PWD":/work -w /work \
  -v aiops-pip-cache:/root/.cache/pip \
  -e AIOPS_WEBHOOK_TOKEN -e CHAOS_TOKEN -e N8N_URL -e AGENT_TIMEOUT_S \
  python:3.13-alpine sh -c '
    pip install -q --root-user-action=ignore -r requirements-dev.txt &&
    python -m pytest -p no:cacheprovider --junitxml=reports/junit.xml "$@"
  ' pytest "$@"
