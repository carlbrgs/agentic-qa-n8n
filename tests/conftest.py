"""Configuration commune des tests qui parlent au système en marche.

Les tests tournent dans un conteneur branché sur le réseau Docker « aiops »
(voir scripts/run-tests.sh) : n8n, Prometheus et demo-app y sont joignables
par leur nom. Chaque URL peut être surchargée par une variable d'environnement.
"""
import os
import time

import pytest
import requests

N8N_URL = os.environ.get("N8N_URL", "http://n8n:5678").rstrip("/")
PROMETHEUS_URL = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090").rstrip("/")
DEMO_APP_URL = os.environ.get("DEMO_APP_URL", "http://demo-app:8000").rstrip("/")
WEBHOOK_TOKEN = os.environ.get("AIOPS_WEBHOOK_TOKEN", "")
CHAOS_TOKEN = os.environ.get("CHAOS_TOKEN", "")
# Une question à l'orchestrateur peut attendre la file de la passerelle LLM.
AGENT_TIMEOUT_S = float(os.environ.get("AGENT_TIMEOUT_S", "200"))


def pytest_collection_modifyitems(config, items):
    if not WEBHOOK_TOKEN:
        skip = pytest.mark.skip(reason="AIOPS_WEBHOOK_TOKEN absent : système non joignable")
        for item in items:
            if "unit" not in item.nodeid.split("/"):
                item.add_marker(skip)


def webhook(path, payload, timeout=30):
    """POST vers un webhook n8n protégé par le jeton X-AIOPS-Token."""
    return requests.post(
        f"{N8N_URL}/webhook/{path}",
        json=payload,
        headers={"X-AIOPS-Token": WEBHOOK_TOKEN},
        timeout=timeout,
    )


def chaos(action, payload=None):
    r = requests.post(
        f"{DEMO_APP_URL}/chaos/{action}",
        json=payload or {},
        headers={"X-Chaos-Token": CHAOS_TOKEN},
        timeout=10,
    )
    r.raise_for_status()
    return r.json()


def prometheus_up(job="demo-app"):
    r = requests.get(f"{PROMETHEUS_URL}/api/v1/query", params={"query": f'up{{job="{job}"}}'}, timeout=10)
    r.raise_for_status()
    result = r.json()["data"]["result"]
    return int(float(result[0]["value"][1])) if result else None


def wait_until(predicate, timeout=60, step=2, what="condition"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(step)
    raise AssertionError(f"délai dépassé en attendant : {what}")


@pytest.fixture
def ask():
    """Pose une question à l'orchestrateur et renvoie la réponse JSON (HTTP 200 exigé)."""
    def _ask(question):
        r = webhook("aiops/ask", {"question": question}, timeout=AGENT_TIMEOUT_S)
        assert r.status_code == 200, f"orchestrateur en erreur ({r.status_code}) : {r.text[:500]}"
        body = r.json()
        assert body.get("output"), f"réponse sans diagnostic : {body}"
        return body
    return _ask


@pytest.fixture
def demo_app_down():
    """Simule une panne de demo-app (up = 0 dans Prometheus), puis la répare."""
    chaos("down", {"down": True})
    try:
        wait_until(lambda: prometheus_up() == 0, what="up{job=demo-app} == 0")
        yield
    finally:
        chaos("reset")
        wait_until(lambda: prometheus_up() == 1, what="up{job=demo-app} == 1")


def tool_calls(body):
    """Extrait la trajectoire de l'agent : [(outil, arguments), ...]."""
    return [(s["action"]["tool"], s["action"].get("toolInput") or {}) for s in body.get("intermediateSteps") or []]
