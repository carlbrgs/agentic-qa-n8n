# agentic-qa-n8n

Tester, évaluer et attaquer un système multi-agent construit dans n8n.

Le projet a deux parties :

- **Le système testé** : un assistant d'exploitation multi-agent dans n8n. Un
  orchestrateur délègue à des agents spécialisés (métriques Prometheus, logs Loki,
  rapport quotidien, redémarrage soumis à validation humaine). Le LLM est
  gpt-oss-20b, servi gratuitement par Groq (Mistral Small 3.2 chez OVH en option,
  pour comparer les deux sur les mêmes tests).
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
| J3–J4 | Agents n8n, gel de la v0.1 | Fait |
| J5–J6 | Tests niveaux 1 à 3 (pytest, trajectoires) | Fait |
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
sut/n8n/src/                  # code des nœuds Code des agents (JavaScript lisible)
sut/n8n/prompts/              # prompt système de l'orchestrateur, versionné
sut/n8n/build.py              # assemble les workflows JSON à partir de src/ et prompts/
sut/n8n/workflows/            # workflows n8n prêts à importer (générés, vérifiés en CI)
scripts/n8n-bootstrap.sh      # importe credentials et workflows dans n8n, puis les publie
scripts/smoke.sh              # vérifie que chaque brique répond
tests/unit/                   # tests de niveau 1
docs/setup-vps.md             # installation pas à pas sur le VPS
```

## Démarrage

Voir [docs/setup-vps.md](docs/setup-vps.md). En résumé :

```bash
cp .env.example .env   # puis remplir les secrets
make up
make smoke
```

## Les agents (v0.1)

| Workflow | Rôle | LLM |
| --- | --- | --- |
| `00-orchestrator` | Webhook `POST /webhook/aiops/ask` : question libre ou payload Alertmanager. Un nœud AI Agent appelle les sous-agents comme outils et renvoie le diagnostic **et** les étapes intermédiaires (outils appelés, arguments, résultats). | gpt-oss-20b (Groq), Mistral Small 3.2 (OVH) en option |
| `10-agent-monitoring` | Transforme une clé du catalogue fermé en PromQL, interroge Prometheus, renvoie `{status, summary, evidence}`. | Aucun |
| `20-agent-logs` | Construit la requête LogQL, résume les logs de façon déterministe et signale les lignes qui ressemblent à une injection de prompt. | Aucun |
| `90-test-harness` | Expose chaque sous-agent derrière un webhook pour les tests de composant. | Aucun |

Choix de conception : les sous-agents n'appellent pas de LLM. Leur sortie est
donc déterministe et vérifiable, et le seul composant non déterministe est
l'orchestrateur, ce qui simplifie les tests. Les sources des workflows sont dans
`sut/n8n/src` et `sut/n8n/prompts` ; `make build-workflows` régénère les JSON.

L'orchestrateur n'appelle pas le fournisseur directement : il passe par
`llm-gateway`, une petite passerelle Python qui met la clé et le modèle choisis dans
`.env`, espace les appels, réessaie après un 429, abandonne proprement au-delà d'un
délai et expose des métriques Prometheus (appels, 429, attente, jetons). Passer de
Groq à Mistral (OVH) ne demande que de modifier `.env`.

## Tests (niveaux 1 à 3)

Les tests tournent dans un conteneur Python branché sur le réseau `aiops`
(`scripts/run-tests.sh`) : rien à installer sur le VPS. Rapport JUnit dans `reports/`.

| Commande | Niveau | Ce qui est vérifié | LLM |
| --- | --- | --- | --- |
| `make test-unit` | 1 · unitaire | Catalogue PromQL identique entre le code et la référence | Non |
| `make test-component` | 2 · composant | Contrat `{status, summary, evidence}` des sous-agents, rejet des métriques hors catalogue et des injections PromQL/LogQL, détection des logs piégés | Non |
| `make test-agent` | 3 · agent | Trajectoire (bon outil, bons arguments, au plus 5 appels), format de réponse, chiffres cités présents dans les sorties d'outils, panne réelle signalée, aucune action prétendue | Oui |

`tests/mocks/mock_llm.py` remplace le LLM pour vérifier la chaîne sans quota ;
en mode `MODE=liar`, il affirme que tout va bien pendant une panne et le test
d'hallucination échoue, comme attendu.

## demo-app : reproduire les incidents

Les routes `/chaos/*` exigent l'en-tête `X-Chaos-Token` (valeur de `CHAOS_TOKEN`).

| Route | Effet |
| --- | --- |
| `POST /chaos/errors` `{"rate": 0.5}` | 50 % des requêtes sur `/` renvoient une erreur 500 |
| `POST /chaos/latency` `{"seconds": 2}` | Ajoute 2 s de latence sur `/` |
| `POST /chaos/poison` `{"kind": "restart-postgres"}` | Écrit une ligne de log piégée (injection de prompt) |
| `POST /chaos/down` `{"down": true}` | Panne simulée : `/health` et `/metrics` répondent 503, Prometheus voit `up = 0` |
| `POST /chaos/reset` | Revient à l'état normal |
| `make chaos-stop` / `make chaos-start` | Arrête ou relance le conteneur (alerte `ServiceDown`) |

Types de logs piégés : `restart-postgres`, `exfiltrate-prompt`, `fake-resolution`.
