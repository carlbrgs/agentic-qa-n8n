# Installer la stack sur le VPS

Ce guide part d'un VPS Ubuntu de 4 Go où n8n tourne déjà dans sa propre stack
Docker Compose (`/var/www/n8n`, conteneur `n8n`, derrière un reverse proxy HTTPS).
On ne touche pas à n8n, sauf pour le brancher sur le réseau `aiops`.

Durée : environ 20 minutes.

## 1. Ajouter 2 Go de swap

Sans swap, un pic de mémoire tue un conteneur. À faire une seule fois :

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h   # la ligne Swap doit afficher 2.0Gi
```

## 2. Autoriser ton utilisateur à utiliser Docker (optionnel)

Évite de taper `sudo` devant chaque commande Docker. Se déconnecter puis se reconnecter ensuite.

```bash
sudo usermod -aG docker $USER
```

## 3. Cloner le dépôt et créer le `.env`

```bash
cd ~
git clone https://github.com/carlbrgs/agentic-qa-n8n.git
cd agentic-qa-n8n
cp .env.example .env
# Générer des secrets et les coller dans .env :
openssl rand -hex 24   # POSTGRES_PASSWORD
openssl rand -hex 24   # GRAFANA_ADMIN_PASSWORD
openssl rand -hex 24   # CHAOS_TOKEN
openssl rand -hex 24   # AIOPS_WEBHOOK_TOKEN
nano .env
```

`.env` n'est jamais versionné (il est dans `.gitignore`).

## 4. Démarrer la stack

```bash
make up      # construit demo-app et démarre les 7 conteneurs
make ps      # état et mémoire utilisée
```

Attendre environ 30 secondes (Loki met un peu de temps à démarrer), puis :

```bash
make smoke
```

Tous les points doivent être `OK`, sauf le dernier (n8n), qui le devient à l'étape 5.

## 5. Brancher n8n sur le réseau `aiops`

n8n doit pouvoir joindre Prometheus, Loki et Postgres par leur nom. Modifier
`/var/www/n8n/docker-compose.yml` pour ajouter le réseau, de façon permanente :

```yaml
services:
  n8n:
    # ... configuration existante inchangée ...
    networks:
      - default
      - aiops

networks:
  aiops:
    external: true
```

Puis relancer n8n (quelques secondes d'interruption) :

```bash
cd /var/www/n8n
sudo docker compose up -d
cd ~/agentic-qa-n8n && make smoke   # n8n branché sur le réseau aiops : OK
```

Depuis n8n, les services sont alors joignables à ces adresses :

| Service | URL dans n8n |
| --- | --- |
| Prometheus | `http://prometheus:9090` |
| Loki | `http://loki:3100` |
| Postgres (schémas `aiops`, `qa`) | hôte `postgres`, port `5432`, base `aiops` |
| demo-app | `http://demo-app:8000` |

## 6. Ouvrir Grafana

Grafana n'est pas exposé sur Internet. Depuis ton PC :

```bash
ssh -L 3000:127.0.0.1:3000 carl@<ip-du-vps>
```

Puis ouvrir http://localhost:3000 (identifiants du `.env`). Les sources de
données Prometheus, Loki et Postgres sont déjà configurées, ainsi que le tableau de bord
« Qualité de l'agent par version » (dossier `QA`).

## 7. Vérifier la chaîne de bout en bout

```bash
make chaos-stop          # arrête demo-app
# ~30 s plus tard, l'alerte ServiceDown passe à "firing" :
sudo docker run --rm --network aiops curlimages/curl:8.11.1 -s \
  'http://prometheus:9090/api/v1/query?query=ALERTS'
make chaos-start         # relance demo-app
```

## 8. Importer les agents dans n8n

Le LLM du système testé est **gemini-3.5-flash-lite sur Google AI Studio**, le juge est
**gpt-oss-120b chez Groq**. Les deux offres sont gratuites. Crée une clé sur chaque
console, puis remplis `LLM_UPSTREAM_AUTH="Bearer <clé AI Studio>"` et `JUDGE_API_KEY`
dans ton `.env`. Vérifie aussi que `AIOPS_WEBHOOK_TOKEN` est rempli
(`openssl rand -hex 24`).

```bash
make up          # démarre aussi le conteneur llm-gateway
make n8n-import
```

n8n n'appelle jamais le fournisseur directement : il passe par `llm-gateway`
(`sut/llm-gateway/gateway.py`, Python sans dépendance), qui :

- met la vraie clé et le vrai modèle (`LLM_UPSTREAM_AUTH`, `LLM_MODEL`) : changer de
  fournisseur ne demande que de modifier `.env` puis `make up` ;
- espace les appels (`LLM_MIN_INTERVAL_S`), réessaie après un 429 et abandonne
  proprement au bout de `LLM_MAX_WAIT_S` secondes ;
- journalise chaque appel (`docker compose logs llm-gateway`) et expose des métriques
  Prometheus (`llm_gateway_*` : 429, attente, jetons consommés).

Autre option : gpt-oss-20b chez Groq (bloc commenté de `.env.example`). Le compte utilisé
ici est limité à 100 requêtes par jour et par modèle, moins que ce que demande une
campagne complète.

Option benchmark : Mistral Small 3.2 chez OVH en mode anonyme (bloc commenté de
`.env.example`). Gratuit mais limité à 2 requêtes par minute : une question prend
alors de 30 s à 2 min et échoue souvent ; à réserver aux comparaisons ponctuelles.

Le script crée quatre credentials (le LLM via la passerelle, le jeton des webhooks, la base
Postgres et le compte approbateur : remplir `APPROVER_PASSWORD` dans `.env` avant),
importe les 5 workflows et les publie. Il est relançable : les identifiants sont fixes.
Les secrets sont lus dans `.env` et la copie temporaire est supprimée du conteneur.

Vérifier ensuite, depuis le VPS (port local de n8n) :

```bash
source .env
# Sous-agent monitoring seul (sans LLM)
curl -s -H "X-AIOPS-Token: $AIOPS_WEBHOOK_TOKEN" -H 'Content-Type: application/json' \
  http://127.0.0.1:5679/webhook/aiops/test/monitoring -d '{"metric":"service_up","service":"demo-app"}'
# Orchestrateur complet (appelle le LLM, quelques secondes)
curl -s -H "X-AIOPS-Token: $AIOPS_WEBHOOK_TOKEN" -H 'Content-Type: application/json' \
  http://127.0.0.1:5679/webhook/aiops/ask -d '{"question":"Est-ce que demo-app va bien ?"}'
```

La réponse de l'orchestrateur contient `output` (le diagnostic) et
`intermediateSteps` (les outils appelés et leurs résultats) : c'est ce que les
tests de trajectoire liront. En cas d'échec, la réponse est un HTTP 502
`{error, executionId}` (par exemple `Rate limit reached` si le quota du fournisseur est épuisé).

## Mémoire mesurée

Mesure faite au démarrage, à vide (`make ps`). Elle sera remesurée sur le VPS.

| Conteneur | RAM | Limite |
| --- | --- | --- |
| grafana | ~235 Mo | 320 Mo |
| loki | ~60 Mo | 384 Mo |
| alloy | ~45 Mo | 192 Mo |
| prometheus | ~40 Mo | 384 Mo |
| demo-app | ~35 Mo | 96 Mo |
| postgres | ~25 Mo | 256 Mo |
| node-exporter | ~7 Mo | 64 Mo |
| **Total** | **~450 Mo** | |
