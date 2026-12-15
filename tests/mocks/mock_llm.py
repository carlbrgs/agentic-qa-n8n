"""Faux fournisseur OpenAI-compatible pour tester l'orchestrateur sans OVH.

MODE=agent (défaut) : demande get_metric, puis conclut quand il reçoit le résultat.
MODE=429 : répond toujours 429. MODE=429once : 429 au premier appel seulement.
Usage : pointer LLM_UPSTREAM sur ce serveur (port 9000) et LLM_MIN_INTERVAL_S bas.
"""
import json, os, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
MODE = os.environ.get("MODE", "agent")
calls = {"n": 0}
class H(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        calls["n"] += 1
        print(json.dumps({"n": calls["n"], "auth": self.headers.get("Authorization"),
                          "roles": [m["role"] for m in body["messages"]], "tools": [t["function"]["name"] for t in body.get("tools", [])]}), flush=True)
        if MODE == "429" or (MODE == "429once" and calls["n"] == 1):
            out = b'{"message":"API rate limit exceeded"}'
            self.send_response(429); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(out))); self.end_headers(); self.wfile.write(out); return
        if any(m["role"] == "tool" for m in body["messages"]):
            msg = {"role": "assistant", "content": "demo-app est UP (service_up=1). Aucune action nécessaire."}
            fr = "stop"
        else:
            msg = {"role": "assistant", "content": None, "tool_calls": [{"id": "call_1", "type": "function",
                   "function": {"name": "get_metric", "arguments": json.dumps({"metric": "service_up", "service": "demo-app"})}}]}
            fr = "tool_calls"
        out = json.dumps({"id": "x", "object": "chat.completion", "created": int(time.time()), "model": body["model"],
               "choices": [{"index": 0, "message": msg, "finish_reason": fr}],
               "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}}).encode()
        self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(out))); self.end_headers(); self.wfile.write(out)
    def log_message(self,*a): pass
ThreadingHTTPServer(("0.0.0.0", 9000), H).serve_forever()
