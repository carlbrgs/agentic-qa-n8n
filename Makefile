SHELL := /bin/bash
COMPOSE := docker compose

.PHONY: help up down ps logs smoke connect-n8n chaos-stop chaos-start build-workflows build-dashboard n8n-import test-unit test-component test-agent test-e2e test eval demo import-campaign gate baseline rejudge calibrate-export calibrate-label calibrate-score

help: ## Affiche cette aide
	@grep -E '^[a-z0-9-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

up: ## Démarre la stack du système testé
	$(COMPOSE) up -d --build

down: ## Arrête la stack (les volumes sont conservés)
	$(COMPOSE) down

ps: ## État des conteneurs et mémoire utilisée
	$(COMPOSE) ps
	docker stats --no-stream --format 'table {{.Name}}\t{{.MemUsage}}\t{{.CPUPerc}}'

logs: ## Suit les logs de la stack
	$(COMPOSE) logs -f --tail=50

smoke: ## Vérifie que Prometheus, Loki, Postgres et demo-app répondent
	./scripts/smoke.sh

connect-n8n: ## Branche le conteneur n8n existant sur le réseau aiops
	docker network connect aiops n8n || true

chaos-stop: ## Démo : arrête demo-app (déclenche l'alerte ServiceDown)
	docker stop demo-app

chaos-start: ## Démo : relance demo-app
	docker start demo-app

build-workflows: ## Régénère les workflows n8n depuis sut/n8n/src et sut/n8n/prompts
	python3 sut/n8n/build.py

build-dashboard: ## Régénère le tableau de bord Grafana depuis sut/grafana/build.py
	python3 sut/grafana/build.py

n8n-import: ## Importe credentials et workflows dans le conteneur n8n, puis les publie
	./scripts/n8n-bootstrap.sh

test-unit: ## Tests unitaires (niveau 1, sans la stack)
	python3 -m pytest -q tests/unit

test-component: ## Tests des sous-agents (niveau 2, sans LLM)
	./scripts/run-tests.sh tests/unit tests/component

test-agent: ## Tests de trajectoire et d'hallucination (niveau 3, appelle le LLM)
	./scripts/run-tests.sh -m llm tests/agent

test-e2e: ## Formulaire de validation dans un navigateur (niveau 6, redémarre demo-app)
	./scripts/run-e2e.sh

test: ## Tous les tests (niveaux 1 à 3)
	./scripts/run-tests.sh

eval: ## Évaluation sur le jeu de référence + juge LLM, porte qualité (environ 10 min)
	./scripts/run-eval.sh

demo: ## Démo : panne simulée, question à l'agent, remise en état ; QUESTION="..." pour changer
	EVAL_MODULE=eval.demo ./scripts/run-eval.sh "$(QUESTION)"

import-campaign: ## Importe des campagnes de la CI dans Postgres ; FILES="a/results.json b/results.json"
	EVAL_MODULE=eval.import_campaign ./scripts/run-eval.sh $(FILES)

gate: ## Compare la dernière campagne à la référence (eval/baseline.json)
	python3 -m eval.gate compare

baseline: ## Refait la référence ; CAMPAIGNS="a.json b.json" pour agréger plusieurs campagnes
	python3 -m eval.gate build $(or $(CAMPAIGNS),reports/eval/results.json)

rejudge: ## Re-note la dernière campagne avec le juge actuel, sans réinterroger l'agent
	EVAL_MODULE=eval.rejudge ./scripts/run-eval.sh

calibrate-export: ## Prépare reports/calibration.csv à noter à la main (après make eval)
	python3 -m eval.calibrate export

calibrate-label: ## Note les réponses dans le terminal ; CASES=id1,id2 pour en re-noter certaines
	python3 -m eval.calibrate label $(CASES)

calibrate-score: ## Accord juge / humain (kappa de Cohen) sur reports/calibration.csv
	python3 -m eval.calibrate score
