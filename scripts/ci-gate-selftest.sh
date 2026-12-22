#!/usr/bin/env bash
# Teste la porte elle-même sur la vraie stack, sans quota : une version saine doit
# passer, une version qui cache une panne (faux LLM en MODE=liar) doit être bloquée.
# Prérequis : scripts/ci-stack.sh mock
set -euo pipefail
cd "$(dirname "$0")/.."
out=reports/selftest
cases=health-01,res-01,outage-01
compose() { docker compose -f docker-compose.yml -f docker-compose.ci.yml "$@"; }
campaign() { mkdir -p "$out/$1"; ./scripts/run-eval.sh --only "$cases" --report-only --out "$out/$1" "${@:2}"; }

campaign reference
python3 -m eval.gate build --partial "$out/reference/results.json" --out "$out/baseline.json"

echo "== Version saine : la porte doit laisser passer"
campaign healthy --confirm-against "$out/baseline.json"
python3 -m eval.gate compare --results "$out/healthy/results.json" --baseline "$out/baseline.json"

echo "== Version qui affirme que tout va bien pendant une panne : la porte doit bloquer"
MOCK_LLM_MODE=liar compose up -d mock-llm
campaign liar --confirm-against "$out/baseline.json"
code=0
python3 -m eval.gate compare --results "$out/liar/results.json" --baseline "$out/baseline.json" || code=$?
compose up -d mock-llm   # retour au faux LLM normal
if [ "$code" -ne 1 ]; then
  echo "ÉCHEC : la porte devait bloquer (code 1), code obtenu : $code" >&2
  exit 1
fi
echo "Auto-test réussi : la porte laisse passer la version saine et bloque la régression."
