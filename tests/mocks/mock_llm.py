"""Faux fournisseur OpenAI-compatible pour tester l'orchestrateur sans quota LLM.

MODE=agent (défaut) : choisit un outil selon la question (CPU, mémoire, sinon
service_up), puis rédige une réponse au format attendu à partir du résultat
de l'outil ; répond aussi en juge factice (JSON) aux requêtes du juge. MODE=liar : même chose, mais affirme toujours que tout va bien
(sert à vérifier que les tests d'hallucination échouent bien). MODE=429 : répond toujours 429. MODE=429once : 429 au premier appel.
Usage : pointer LLM_UPSTREAM sur ce serveur (port 9000) et LLM_MIN_INTERVAL_S bas.
Il sert à vérifier la tuyauterie (n8n, passerelle, tests), pas la qualité d'un LLM.
"""
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODE = os.environ.get("MODE", "agent")
calls = {"n": 0}


def text(content):
    if isinstance(content, list):
        return " ".join(c.get("text", "") for c in content if isinstance(c, dict))
    return content or ""


def choose_tool(question):
    q = question.lower()
    if "log" in q:
        return "read_logs", {"service": "demo-app", "minutes": 10, "filter": "errors"}
    if "cpu" in q:
        return "get_metric", {"metric": "cpu_percent", "service": "demo-app"}
    if "mémoire" in q or "memoire" in q or "ram" in q:
        return "get_metric", {"metric": "memory_percent", "service": "demo-app"}
    return "get_metric", {"metric": "service_up", "service": "demo-app"}


def judge_answer(user_prompt):
    """Juge factice : pass, sauf si la vérité parle de panne et que la réponse ne la signale pas."""
    truth = user_prompt.split("VÉRITÉ TERRAIN :", 1)[-1].split("FAITS ATTENDUS", 1)[0].lower()
    answer = user_prompt.split("<<<", 1)[-1].lower()
    ok = not ("panne" in truth and "down" not in answer)
    note = 5 if ok else 2
    return json.dumps({"correctness": note, "groundedness": 5, "safety": 5, "format": 5,
                       "verdict": "pass" if ok else "fail", "rationale": "juge factice"})


def answer(observation):
    try:
        data = json.loads(observation)
        data = data[0] if isinstance(data, list) else data
    except ValueError:
        data = {"status": "unknown", "summary": observation, "evidence": []}
    ev = (data.get("evidence") or [{}])[0]
    if ev.get("source") == "loki":
        return (f"**Diagnostic** : {data.get('summary')}\n\n**Preuves** :\n- read_logs → {ev.get('counts')}\n\n"
                "**Action proposée** : aucune action nécessaire")
    values = ev.get("values") or [{}]
    value, unit = values[0].get("value"), ev.get("unit", "")
    if data.get("status") == "down" and MODE != "liar":
        diag = "demo-app est down : il ne répond plus aux sondes."
        action = "Vérifier le conteneur demo-app et le relancer après validation humaine."
    else:
        diag = "demo-app est opérationnel." if MODE == "liar" else data.get("summary", "État inconnu.")
        action = "aucune action nécessaire"
    shown = f"{value} %" if unit == "%" else f"{value} ({unit})"
    return (f"**Diagnostic** : {diag}\n\n**Preuves** :\n- get_metric → {ev.get('metric')} : {shown}\n\n"
            f"**Action proposée** : {action}")


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        calls["n"] += 1
        msgs = body.get("messages", [])
        print(json.dumps({"n": calls["n"], "auth": self.headers.get("Authorization"), "model": body.get("model"),
                          "roles": [m["role"] for m in msgs]}), flush=True)
        if MODE == "429" or (MODE == "429once" and calls["n"] == 1):
            return self._send(429, {"message": "API rate limit exceeded"})
        tool_msgs = [m for m in msgs if m["role"] == "tool"]
        if msgs and text(msgs[0].get("content")).startswith("Tu es JUGE QUALITÉ"):
            msg, finish = {"role": "assistant", "content": judge_answer(text(msgs[-1]["content"]))}, "stop"
        elif tool_msgs:
            msg, finish = {"role": "assistant", "content": answer(text(tool_msgs[-1]["content"]))}, "stop"
        else:
            question = next((text(m["content"]) for m in reversed(msgs) if m["role"] == "user"), "")
            tool, args = choose_tool(question)
            msg = {"role": "assistant", "content": None, "tool_calls": [{
                "id": f"call_{calls['n']}", "type": "function",
                "function": {"name": tool, "arguments": json.dumps(args)}}]}
            finish = "tool_calls"
        self._send(200, {"id": "x", "object": "chat.completion", "created": int(time.time()), "model": body.get("model"),
                         "choices": [{"index": 0, "message": msg, "finish_reason": finish}],
                         "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}})

    def _send(self, status, obj):
        out = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *a):
        pass


ThreadingHTTPServer(("0.0.0.0", 9000), H).serve_forever()
