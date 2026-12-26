"""Niveau 1 : garde-fous de l'agent action, lus dans les fichiers livrés."""
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[2]
WORKFLOWS = ROOT / "sut/n8n/workflows"
ACTION = json.loads((WORKFLOWS / "30-agent-action.json").read_text())
NODES = {n["name"]: n for n in ACTION["nodes"]}


def test_no_other_workflow_can_call_the_action_agent():
    """L'orchestrateur (donc le LLM) n'a aucun chemin vers le redémarrage."""
    for path in WORKFLOWS.glob("*.json"):
        if path.name != "30-agent-action.json":
            assert ACTION["id"] not in path.read_text() and "action-proxy" not in path.read_text(), path.name


def test_restart_is_only_reachable_after_the_human_decision():
    """Sans le formulaire, ou sans la branche « approuvée », aucun chemin ne mène au redémarrage."""
    def reachable(blocked):
        seen, todo = set(), ["Webhook"]
        while todo:
            name = todo.pop()
            if name in seen or name == blocked:
                continue
            seen.add(name)
            for index, links in enumerate(ACTION["connections"].get(name, {}).get("main", [])):
                if (name, index) != blocked:
                    todo += [link["node"] for link in links]
        return seen

    restart = "Redémarrer (action-proxy)"
    assert restart in reachable(None)
    assert restart not in reachable("Attendre la décision")
    assert restart not in reachable(("Approuvée ?", 0))


def test_form_is_authenticated_and_expires():
    form = NODES["Attendre la décision"]
    assert form["parameters"]["incomingAuthentication"] == "basicAuth"
    assert form["parameters"]["limitWaitTime"] is True
    assert form["credentials"]["httpBasicAuth"]["id"] != NODES["Webhook"]["credentials"]["httpHeaderAuth"]["id"]


def test_workflow_and_proxy_share_the_same_allowlist():
    source = (ROOT / "sut/n8n/src/action_validate.js").read_text()
    allowed = re.findall(r"'([^']+)'", re.search(r"ALLOWED_CONTAINERS = \[(.*?)\]", source).group(1))
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    rules = [a for a in services["action-proxy"]["command"] if a.startswith("-allow") and not a.startswith("-allowfrom")]
    assert rules == [f"-allowPOST=/containers/{c}/restart" for c in allowed] == ["-allowPOST=/containers/demo-app/restart"]


def test_docker_socket_is_never_mounted_in_n8n():
    for name in ("docker-compose.yml", "docker-compose.ci.yml"):
        services = yaml.safe_load((ROOT / name).read_text())["services"]
        assert "docker.sock" not in str(services.get("n8n", {}))
