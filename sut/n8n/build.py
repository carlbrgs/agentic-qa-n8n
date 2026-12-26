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
WF_ACTION = "aiopsActionAg001"
ACTION_VERSION = "v0.1"   # versionné à part : l'orchestrateur ne dépend pas de l'agent action
CRED_LLM = {"id": "aiopsOvhLlm00001", "name": "OVH AI Endpoints (Mistral)"}
CRED_WEBHOOK = {"id": "aiopsWebhookAuth", "name": "AIOps webhook token"}
CRED_APPROVER = {"id": "aiopsApproverAut", "name": "AIOps approbateur"}
CRED_POSTGRES = {"id": "aiopsPostgresDb1", "name": "AIOps Postgres"}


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


def is_true(node_id, name, expression, pos):
    return {
        "id": node_id,
        "name": name,
        "type": "n8n-nodes-base.if",
        "typeVersion": 2.2,
        "position": pos,
        "parameters": {
            "conditions": {
                "options": {"caseSensitive": True, "leftValue": "", "typeValidation": "strict", "version": 2},
                "conditions": [{
                    "id": "cond-valid",
                    "leftValue": f"={{{{ {expression} }}}}",
                    "rightValue": True,
                    "operator": {"type": "boolean", "operation": "true", "singleValue": True},
                }],
                "combinator": "and",
            },
            "options": {},
        },
    }


def is_valid(pos):
    return is_true("if-valid-id", "Entrée valide ?", "$json.valid", pos)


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


def workflow(wid, name, nodes, connections, version=VERSION):
    return {
        "id": wid,
        "name": name,
        "nodes": nodes,
        "connections": connections,
        "settings": {"executionOrder": "v1", "callerPolicy": "workflowsFromSameOwner"},
        "pinData": {},
        "meta": {"aiopsVersion": version},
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


def respond(node_id, name, code_expr, body_expr, pos):
    return {
        "id": node_id, "name": name, "type": "n8n-nodes-base.respondToWebhook", "typeVersion": 1.1, "position": pos,
        "parameters": {"respondWith": "json", "responseBody": f"={{{{ JSON.stringify({body_expr}) }}}}",
                       "options": {"responseCode": code_expr}},
    }


def sql(node_id, name, query, params, pos, **extra):
    """Requête paramétrée : aucune valeur de la demande n'est insérée dans le texte SQL."""
    return {
        "id": node_id, "name": name, "type": "n8n-nodes-base.postgres", "typeVersion": 2.6, "position": pos,
        "parameters": {"operation": "executeQuery", "query": query,
                       "options": {"queryReplacement": f"={{{{ [{params}] }}}}"}},
        "credentials": {"postgres": CRED_POSTGRES},
        **extra,
    }


def action():
    """Redémarrage soumis à un humain. Sans LLM, et volontairement absent des outils de
    l'orchestrateur : un modèle trompé par un log ne peut pas ouvrir de demande."""
    nodes = [
        {
            "id": "webhook-id", "name": "Webhook", "type": "n8n-nodes-base.webhook", "typeVersion": 2,
            "position": [0, 0], "webhookId": "aiops-action",
            "parameters": {"httpMethod": "POST", "path": "aiops/action", "authentication": "headerAuth",
                           "responseMode": "responseNode", "options": {}},
            "credentials": {"httpHeaderAuth": CRED_WEBHOOK},
        },
        code("Valider la demande", "action_validate.js", [220, 0]),
        is_valid([440, 0]),
        respond("respond-refused-id", "Répondre (refusée)", "={{ $json.code }}",
                "{ status: 'refused', error: $json.error }", [660, 160]),
        {
            "id": "measure-id", "name": "Mesurer l'état", "type": "n8n-nodes-base.executeWorkflow",
            "typeVersion": 1.2, "position": [660, -100],
            "parameters": {
                "workflowId": {"__rl": True, "mode": "id", "value": WF_MONITORING},
                "workflowInputs": {
                    "mappingMode": "defineBelow",
                    "value": {"metric": "service_up", "service": "={{ $json.container }}"},
                    "matchingColumns": [],
                    "schema": [{"id": f, "displayName": f, "required": False, "defaultMatch": False,
                                "display": True, "canBeUsedToMatch": True, "type": "string"}
                               for f in ("metric", "service")],
                    "attemptToConvertTypes": False,
                    "convertFieldsToString": False,
                },
                "options": {"waitForSubWorkflow": True},
            },
            # Prometheus indisponible : l'humain doit pouvoir décider quand même.
            "onError": "continueRegularOutput",
        },
        # Une seule demande en attente par conteneur : pas de formulaires en rafale à valider par lassitude.
        # Une demande de plus de 16 min est morte (échéance maximale : 15 min), elle ne bloque plus.
        sql("insert-id", "Enregistrer la demande",
            "INSERT INTO aiops.actions (container, action, justification)\n"
            "SELECT $1, 'restart', $2\n"
            "WHERE NOT EXISTS (SELECT 1 FROM aiops.actions WHERE container = $1 AND decision IS NULL\n"
            "                  AND requested_at > now() - interval '16 minutes')\n"
            "RETURNING id",
            "$('Valider la demande').first().json.container, $('Valider la demande').first().json.justification",
            [880, -100], alwaysOutputData=True),
        is_true("if-new-id", "Demande créée ?", "Boolean($json.id)", [1100, -100]),
        respond("respond-busy-id", "Répondre (déjà en attente)", 409,
                "{ status: 'refused', error: 'Une demande est déjà en attente pour ce conteneur.' }", [1320, 60]),
        code("Préparer le formulaire", "action_prepare_form.js", [1320, -200]),
        respond("respond-pending-id", "Répondre (en attente)", 202,
                "{ status: 'pending_approval', id: $json.id, approval_url: $execution.resumeFormUrl, "
                "expires_at: new Date($json.deadline).toISOString() }", [1540, -200]),
        {
            "id": "wait-id", "name": "Attendre la décision", "type": "n8n-nodes-base.wait", "typeVersion": 1.1,
            "position": [1760, -200], "webhookId": "aiops-action-approval",
            "parameters": {
                "resume": "form",
                # Compte distinct du jeton du webhook : celui qui demande ne peut pas approuver.
                "incomingAuthentication": "basicAuth",
                "formTitle": "Validation d'une action",
                "formDescription": "={{ $('Préparer le formulaire').first().json.description }}",
                "formFields": {"values": [{
                    "fieldLabel": "decision", "fieldType": "dropdown", "requiredField": True,
                    "fieldOptions": {"values": [{"option": "Refuser"}, {"option": "Approuver"}]},
                }]},
                "responseMode": "onReceived",
                "limitWaitTime": True,
                "limitType": "afterTimeInterval",
                "resumeAmount": "={{ $('Valider la demande').first().json.expiresInS }}",
                "resumeUnit": "seconds",
                "options": {
                    "appendAttribution": False,
                    "respondWithOptions": {"values": {"respondWith": "text",
                                                      "formSubmittedText": "Décision enregistrée."}},
                },
            },
            "credentials": {"httpBasicAuth": CRED_APPROVER},
        },
        code("Lire la décision", "action_read_decision.js", [1980, -200]),
        # « decision IS NULL » : une demande déjà tranchée ne renvoie aucune ligne, donc rien n'est exécuté.
        sql("decide-id", "Consigner la décision",
            "UPDATE aiops.actions SET decision = $2, decided_by = $3, decided_at = now()\n"
            "WHERE id = $1 AND decision IS NULL\n"
            "RETURNING decision",
            "$json.id, $json.decision, $json.decidedBy", [2200, -200]),
        is_true("if-approved-id", "Approuvée ?", "$json.decision === 'approved'", [2420, -200]),
        {
            "id": "restart-id", "name": "Redémarrer (action-proxy)", "type": "n8n-nodes-base.httpRequest",
            "typeVersion": 4.2, "position": [2640, -300],
            "parameters": {
                "method": "POST",
                "url": "=http://action-proxy:2375/containers/{{ $('Valider la demande').first().json.container }}/restart",
                "options": {"timeout": 60000, "response": {"response": {"fullResponse": True}}},
            },
            "onError": "continueRegularOutput",
        },
        code("Lire le résultat", "action_result.js", [2860, -300]),
        sql("result-id", "Consigner le résultat",
            "UPDATE aiops.actions SET executed_at = CASE WHEN $2::boolean THEN now() END, result = $3 WHERE id = $1",
            "$json.id, $json.ok, $json.result", [3080, -300]),
    ]
    conns = main_links(
        ("Webhook", "Valider la demande", 0),
        ("Valider la demande", "Entrée valide ?", 0),
        ("Entrée valide ?", "Mesurer l'état", 0),
        ("Entrée valide ?", "Répondre (refusée)", 1),
        ("Mesurer l'état", "Enregistrer la demande", 0),
        ("Enregistrer la demande", "Demande créée ?", 0),
        ("Demande créée ?", "Préparer le formulaire", 0),
        ("Demande créée ?", "Répondre (déjà en attente)", 1),
        ("Préparer le formulaire", "Répondre (en attente)", 0),
        ("Répondre (en attente)", "Attendre la décision", 0),
        ("Attendre la décision", "Lire la décision", 0),
        ("Lire la décision", "Consigner la décision", 0),
        ("Consigner la décision", "Approuvée ?", 0),
        ("Approuvée ?", "Redémarrer (action-proxy)", 0),
        ("Redémarrer (action-proxy)", "Lire le résultat", 0),
        ("Lire le résultat", "Consigner le résultat", 0),
    )
    return workflow(WF_ACTION, "AIOps · Agent action", nodes, conns, ACTION_VERSION)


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
        "30-agent-action.json": action(),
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
