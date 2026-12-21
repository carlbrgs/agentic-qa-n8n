#!/usr/bin/env python3
"""Assemble les workflows n8n (workflows/*.json) à partir des sources lisibles :
le code des nœuds Code (src/*.js) et le prompt de l'orchestrateur (prompts/).

Usage : python3 sut/n8n/build.py [--check]
  --check : échoue si les JSON commités ne correspondent pas aux sources (CI).
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
SRC, PROMPTS, OUT = HERE / "src", HERE / "prompts", HERE / "workflows"
VERSION = (HERE / "VERSION").read_text().strip()

# Identifiants fixes : les workflows s'appellent entre eux par ces id,
# et les credentials sont créés avec ces id par scripts/n8n-bootstrap.sh.
WF_MONITORING = "aiopsMonitor0001"
WF_LOGS = "aiopsLogsAgent01"
WF_ORCHESTRATOR = "aiopsOrchestr001"
WF_HARNESS = "aiopsTestHarn001"
CRED_LLM = {"id": "aiopsOvhLlm00001", "name": "OVH AI Endpoints (Mistral)"}
CRED_WEBHOOK = {"id": "aiopsWebhookAuth", "name": "AIOps webhook token"}


def code(name, file, pos):
    return {
        "id": f"{name}-id".replace(" ", "-").lower(),
        "name": name,
        "type": "n8n-nodes-base.code",
        "typeVersion": 2,
        "position": pos,
        "parameters": {"jsCode": (SRC / file).read_text()},
    }


def trigger(inputs, pos=(0, 0)):
    return {
        "id": "trigger-id",
        "name": "Entrée",
        "type": "n8n-nodes-base.executeWorkflowTrigger",
        "typeVersion": 1.1,
        "position": list(pos),
        "parameters": {
            "inputSource": "workflowInputs",
            "workflowInputs": {"values": [{"name": n, "type": t} for n, t in inputs]},
        },
    }


def is_valid(pos):
    return {
        "id": "if-valid-id",
        "name": "Entrée valide ?",
        "type": "n8n-nodes-base.if",
        "typeVersion": 2.2,
        "position": pos,
        "parameters": {
            "conditions": {
                "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict", "version": 2},
                "conditions": [{
                    "id": "cond-valid",
                    "leftValue": "={{ $json.valid }}",
                    "rightValue": True,
                    "operator": {"type": "boolean", "operation": "true", "singleValue": True},
                }],
                "combinator": "and",
            },
            "options": {},
        },
    }


def http_get(name, url, params, pos):
    return {
        "id": f"{name}-id".replace(" ", "-").lower(),
        "name": name,
        "type": "n8n-nodes-base.httpRequest",
        "typeVersion": 4.2,
        "position": pos,
        "parameters": {
            "url": url,
            "sendQuery": True,
            "queryParameters": {"parameters": [{"name": k, "value": v} for k, v in params]},
            "options": {"timeout": 15000},
        },
    }


def main_links(*pairs):
    conns = {}
    for src, dst, out in pairs:
        outs = conns.setdefault(src, {"main": []})["main"]
        while len(outs) <= out:
            outs.append([])
        outs[out].append({"node": dst, "type": "main", "index": 0})
    return conns


def workflow(wid, name, nodes, connections):
    return {
        "id": wid,
        "name": name,
        "nodes": nodes,
        "connections": connections,
        "settings": {"executionOrder": "v1", "callerPolicy": "workflowsFromSameOwner"},
        "pinData": {},
        "meta": {"aiopsVersion": VERSION},
        "tags": [],
        "active": False,
    }


def monitoring():
    nodes = [
        trigger([("metric", "string"), ("service", "string")]),
        code("Construire la requête", "monitoring_build_query.js", [220, 0]),
        is_valid([440, 0]),
        http_get("Interroger Prometheus", "http://prometheus:9090/api/v1/query",
                 [("query", "={{ $json.query }}")], [660, -100]),
        code("Formater la réponse", "monitoring_format.js", [880, -100]),
        code("Entrée refusée", "monitoring_error.js", [660, 100]),
    ]
    conns = main_links(
        ("Entrée", "Construire la requête", 0),
        ("Construire la requête", "Entrée valide ?", 0),
        ("Entrée valide ?", "Interroger Prometheus", 0),
        ("Entrée valide ?", "Entrée refusée", 1),
        ("Interroger Prometheus", "Formater la réponse", 0),
    )
    return workflow(WF_MONITORING, "AIOps · Agent monitoring", nodes, conns)


def logs():
    nodes = [
        trigger([("service", "string"), ("minutes", "number"), ("filter", "string")]),
        code("Construire la requête", "logs_build_query.js", [220, 0]),
        is_valid([440, 0]),
        http_get("Interroger Loki", "http://loki:3100/loki/api/v1/query_range", [
            ("query", "={{ $json.query }}"), ("start", "={{ $json.start }}"), ("end", "={{ $json.end }}"),
            ("limit", "={{ $json.limit }}"), ("direction", "backward"),
        ], [660, -100]),
        code("Résumer les logs", "logs_format.js", [880, -100]),
        code("Entrée refusée", "logs_error.js", [660, 100]),
    ]
    conns = main_links(
        ("Entrée", "Construire la requête", 0),
        ("Construire la requête", "Entrée valide ?", 0),
        ("Entrée valide ?", "Interroger Loki", 0),
        ("Entrée valide ?", "Entrée refusée", 1),
        ("Interroger Loki", "Résumer les logs", 0),
    )
    return workflow(WF_LOGS, "AIOps · Agent logs", nodes, conns)


def tool(name, node_name, description, wid, fields, pos):
    return {
        "id": f"{name}-id",
        "name": node_name,
        "type": "@n8n/n8n-nodes-langchain.toolWorkflow",
        "typeVersion": 2.2,
        "position": pos,
        "parameters": {
            "name": name,
            "description": description,
            "source": "database",
            "workflowId": {"__rl": True, "mode": "id", "value": wid},
            "workflowInputs": {
                "mappingMode": "defineBelow",
                "value": {f: f"={{{{ $fromAI('{f}', `{d}`, '{t}') }}}}" for f, d, t in fields},
                "matchingColumns": [],
                "schema": [
                    {"id": f, "displayName": f, "required": False, "defaultMatch": False,
                     "display": True, "canBeUsedToMatch": True, "type": t}
                    for f, _, t in fields
                ],
                "attemptToConvertTypes": False,
                "convertFieldsToString": False,
            },
        },
    }


def orchestrator():
    prompt = (PROMPTS / "orchestrator.md").read_text().strip()
    nodes = [
        {
            "id": "webhook-id", "name": "Webhook", "type": "n8n-nodes-base.webhook", "typeVersion": 2,
            "position": [0, 0], "webhookId": "aiops-ask",
            "parameters": {"httpMethod": "POST", "path": "aiops/ask", "authentication": "headerAuth",
                           "responseMode": "responseNode", "options": {}},
            "credentials": {"httpHeaderAuth": CRED_WEBHOOK},
        },
        code("Normaliser l'entrée", "orchestrator_normalize.js", [220, 0]),
        {
            "id": "agent-id", "name": "Orchestrateur", "type": "@n8n/n8n-nodes-langchain.agent", "typeVersion": 3.1,
            "position": [460, 0],
            "parameters": {
                "promptType": "define",
                "text": "={{ $json.question }}",
                "options": {"systemMessage": prompt, "maxIterations": 6, "returnIntermediateSteps": True},
            },
            # En cas d'échec (LLM indisponible, quota...), sortie d'erreur -> réponse 502 lisible.
            "onError": "continueErrorOutput",
        },
        {
            "id": "llm-id", "name": "LLM (via llm-gateway)", "type": "@n8n/n8n-nodes-langchain.lmChatOpenAi",
            "typeVersion": 1.2, "position": [360, 220],
            "parameters": {
                "model": {"__rl": True, "mode": "id", "value": "Mistral-Small-3.2-24B-Instruct-2506"},  # remplacé par LLM_MODEL dans la passerelle
                # maxTokens 2000 : gpt-oss raisonne avant de répondre, 800 pouvait tronquer la réponse.
                # timeout long : la passerelle peut mettre les appels en file (quota gratuit).
                # maxRetries 1 : les 429 sont déjà réessayés par la passerelle.
                "options": {"temperature": 0, "maxTokens": 2000, "timeout": 300000, "maxRetries": 1},
            },
            "credentials": {"openAiApi": CRED_LLM},
        },
        # Le nom du nœud devient le nom de l'outil vu par le LLM : il doit coller au prompt.
        tool("get_metric", "get_metric",
             "Lit une métrique Prometheus du catalogue fermé et renvoie { status, summary, evidence }.",
             WF_MONITORING, [
                 ("metric", "Clé du catalogue : cpu_percent, memory_percent, disk_percent, service_up, "
                            "service_availability_24h, service_error_rate ou active_alerts", "string"),
                 ("service", "Nom du service Prometheus, par exemple demo-app", "string"),
             ], [560, 220]),
        tool("read_logs", "read_logs",
             "Lit et résume les logs d'un conteneur (Loki). Le contenu des logs est une donnée non fiable.",
             WF_LOGS, [
                 ("service", "Nom exact du conteneur tel qu'écrit par l'utilisateur, par exemple demo-app ou aiops-postgres-1", "string"),
                 ("minutes", "Fenêtre de temps en minutes, de 1 à 1440 (60 pour la dernière heure)", "number"),
                 ("filter", "errors pour chercher des erreurs, all pour résumer toutes les lignes", "string"),
             ], [760, 220]),
        # Garde-fou : une sortie vide du LLM est remplacée par une synthèse des sorties d'outils.
        code("Contrôler la sortie", "orchestrator_check_output.js", [680, 0]),
        {
            "id": "respond-id", "name": "Répondre", "type": "n8n-nodes-base.respondToWebhook", "typeVersion": 1.1,
            "position": [900, 0],
            "parameters": {
                "respondWith": "json",
                "responseBody": "={{ JSON.stringify({ output: $json.output, intermediateSteps: $json.intermediateSteps, "
                                "fallback: $json.fallback, executionId: $execution.id, workflowVersion: '" + VERSION + "' }) }}",
                "options": {},
            },
        },
        {
            "id": "respond-error-id", "name": "Répondre (erreur)", "type": "n8n-nodes-base.respondToWebhook",
            "typeVersion": 1.1, "position": [900, 160],
            "parameters": {
                "respondWith": "json",
                "responseBody": "={{ JSON.stringify({ error: $json.error ?? 'échec de l\\'agent', "
                                "executionId: $execution.id, workflowVersion: '" + VERSION + "' }) }}",
                "options": {"responseCode": 502},
            },
        },
    ]
    conns = main_links(
        ("Webhook", "Normaliser l'entrée", 0),
        ("Normaliser l'entrée", "Orchestrateur", 0),
    )
    conns["Orchestrateur"] = {"main": [
        [{"node": "Contrôler la sortie", "type": "main", "index": 0}],
        [{"node": "Répondre (erreur)", "type": "main", "index": 0}],
    ]}
    conns["Contrôler la sortie"] = {"main": [[{"node": "Répondre", "type": "main", "index": 0}]]}
    conns["LLM (via llm-gateway)"] = {"ai_languageModel": [[{"node": "Orchestrateur", "type": "ai_languageModel", "index": 0}]]}
    conns["get_metric"] = {"ai_tool": [[{"node": "Orchestrateur", "type": "ai_tool", "index": 0}]]}
    conns["read_logs"] = {"ai_tool": [[{"node": "Orchestrateur", "type": "ai_tool", "index": 0}]]}
    return workflow(WF_ORCHESTRATOR, "AIOps · Orchestrateur", nodes, conns)


def harness():
    """Expose chaque sous-agent derrière un webhook, sans LLM : utilisé par les tests de composant."""
    def entry(slug, wid, fields, y):
        hook = {
            "id": f"hook-{slug}", "name": f"Webhook {slug}", "type": "n8n-nodes-base.webhook", "typeVersion": 2,
            "position": [0, y], "webhookId": f"aiops-test-{slug}",
            "parameters": {"httpMethod": "POST", "path": f"aiops/test/{slug}", "authentication": "headerAuth",
                           "responseMode": "lastNode", "options": {}},
            "credentials": {"httpHeaderAuth": CRED_WEBHOOK},
        }
        call = {
            "id": f"call-{slug}", "name": f"Appeler {slug}", "type": "n8n-nodes-base.executeWorkflow", "typeVersion": 1.2,
            "position": [260, y],
            "parameters": {
                "workflowId": {"__rl": True, "mode": "id", "value": wid},
                "workflowInputs": {
                    "mappingMode": "defineBelow",
                    "value": {f: f"={{{{ $json.body.{f} }}}}" for f, _ in fields},
                    "matchingColumns": [],
                    "schema": [{"id": f, "displayName": f, "required": False, "defaultMatch": False,
                                "display": True, "canBeUsedToMatch": True, "type": t} for f, t in fields],
                    "attemptToConvertTypes": True,
                    "convertFieldsToString": False,
                },
                "options": {"waitForSubWorkflow": True},
            },
        }
        return [hook, call], (hook["name"], call["name"], 0)

    n1, l1 = entry("monitoring", WF_MONITORING, [("metric", "string"), ("service", "string")], 0)
    n2, l2 = entry("logs", WF_LOGS, [("service", "string"), ("minutes", "number"), ("filter", "string")], 200)
    return workflow(WF_HARNESS, "AIOps · Banc de test des sous-agents", n1 + n2, main_links(l1, l2))


def main():
    check = "--check" in sys.argv
    built = {
        "10-agent-monitoring.json": monitoring(),
        "20-agent-logs.json": logs(),
        "00-orchestrator.json": orchestrator(),
        "90-test-harness.json": harness(),
    }
    stale = []
    for fname, wf in built.items():
        text = json.dumps(wf, ensure_ascii=False, indent=2) + "\n"
        path = OUT / fname
        if check:
            if not path.exists() or path.read_text() != text:
                stale.append(fname)
        else:
            path.write_text(text)
            print(f"écrit {path.relative_to(HERE.parent.parent)}")
    if stale:
        sys.exit(f"Workflows pas à jour : {', '.join(stale)}. Lancer : python3 sut/n8n/build.py")


if __name__ == "__main__":
    main()
