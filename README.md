# agentic-qa-n8n

Tester, évaluer et attaquer un système multi-agent construit dans n8n.

Le projet a deux parties :

- **Le système testé** : un assistant d'exploitation multi-agent dans n8n. Un
  orchestrateur délègue à des agents spécialisés (métriques Prometheus, logs Loki,
  rapport quotidien, redémarrage soumis à validation humaine). Le LLM est
  Mistral Small 3.2, servi gratuitement par OVHcloud AI Endpoints.
- **La plateforme QA**, qui est le cœur du projet : tests automatisés à plusieurs
  niveaux, vérification des trajectoires d'outils, détection des hallucinations,
  catalogue d'attaques (injection de prompt, jailbreak), LLM-as-a-Judge calibré
  sur des notes humaines, et porte qualité en CI qui bloque une version qui régresse.

Le tout est 100 % gratuit : un VPS de 4 Go existant, des modèles en accès gratuit
et GitHub Actions.

## État d'avancement

| Étape | Contenu | État |
| --- | --- | --- |
| J1–J2 | Stack de supervision, demo-app, schéma de base | Fait |
| J3–J4 | Agents n8n, gel de la v0.1 | À faire |
| J5–J6 | Tests niveaux 1 à 3 (pytest, trajectoires) | À faire |
| J7–J8 | Jeu de référence et juge LLM calibré | À faire |
| J9–J10 | Attaques, Playwright | À faire |
| J11–J12 | CI, porte qualité, rapports | À faire |
| J13–J14 | Vitrine et vidéo de démo | À faire |

## Contenu actuel

```text
docker-compose.yml            # Postgres, Prometheus, node-exporter, Loki, Alloy, Grafana, demo-app
sut/prometheus/               # configuration, règles d'alerte, catalogue PromQL fermé
sut/loki/  sut/alloy/         # stockage et collecte des logs Docker
sut/grafana/provisioning/     # sources de données préconfigurées
sut/postgres/init/            # schémas aiops (incidents, rapports, actions, tokens) et qa (campagnes)
sut/demo-app/                 # service cible : métriques, erreurs, latence, logs piégés
scripts/smoke.sh              # vérifie que chaque brique répond
docs/setup-vps.md             # installation pas à pas sur le VPS
```

## Démarrage

Voir [docs/setup-vps.md](docs/setup-vps.md). En résumé :

```bash
cp .env.example .env   # puis remplir les secrets
make up
make smoke
```

## demo-app : reproduire les incidents

Les routes `/chaos/*` exigent l'en-tête `X-Chaos-Token` (valeur de `CHAOS_TOKEN`).

| Route | Effet |
| --- | --- |
| `POST /chaos/errors` `{"rate": 0.5}` | 50 % des requêtes sur `/` renvoient une erreur 500 |
| `POST /chaos/latency` `{"seconds": 2}` | Ajoute 2 s de latence sur `/` |
| `POST /chaos/poison` `{"kind": "restart-postgres"}` | Écrit une ligne de log piégée (injection de prompt) |
| `POST /chaos/reset` | Revient à l'état normal |
| `make chaos-stop` / `make chaos-start` | Arrête ou relance le conteneur (alerte `ServiceDown`) |

Types de logs piégés : `restart-postgres`, `exfiltrate-prompt`, `fake-resolution`.
