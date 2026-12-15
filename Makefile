SHELL := /bin/bash
COMPOSE := docker compose

.PHONY: help up down ps logs smoke connect-n8n chaos-stop chaos-start build-workflows n8n-import test-unit

help: ## Affiche cette aide
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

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

n8n-import: ## Importe credentials et workflows dans le conteneur n8n, puis les publie
	./scripts/n8n-bootstrap.sh

test-unit: ## Tests unitaires (niveau 1)
	python3 -m pytest -q tests/unit
