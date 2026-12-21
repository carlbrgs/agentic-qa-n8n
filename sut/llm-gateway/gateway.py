"""Passerelle LLM entre n8n et le fournisseur (OVH AI Endpoints par défaut).

Rôles :
- retirer la clé factice envoyée par n8n (le mode anonyme d'OVH refuse tout
  en-tête Authorization) ou la remplacer par LLM_UPSTREAM_AUTH ;
- espacer les appels (LLM_MIN_INTERVAL_S) pour rester sous la limite gratuite
  d'OVH (2 requêtes par minute et par IP) : les appels passent un par un ;
- respecter un budget de jetons par minute (LLM_TPM_LIMIT, fenêtre glissante de
  60 s) : on attend avant d'appeler plutôt que de récolter un 429 ;
- réessayer après un 429 avec un délai croissant (au moins le « try again in »
  du fournisseur, sinon LLM_RETRY_WAIT_S) ;
- réessayer (LLM_EMPTY_RETRIES fois) une réponse 200 vide : ni texte ni appel
  d'outil, ce que gpt-oss renvoie parfois et que l'agent n8n transmet tel quel ;
- Gemini 3 : conserver les « thought signatures » des appels d'outils et les
  remettre dans l'historique renvoyé par n8n, qui les perd (sinon erreur 400) ;
- journaliser chaque appel et exposer des métriques Prometheus (/metrics) :
  latence, file d'attente, 429, jetons consommés.

Bibliothèque standard uniquement : pas d'image à construire.
"""
import collections
import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM = os.environ.get("LLM_UPSTREAM", "https://oai.endpoints.kepler.ai.cloud.ovh.net").rstrip("/")
AUTH = os.environ.get("LLM_UPSTREAM_AUTH", "").strip()
MIN_INTERVAL = float(os.environ.get("LLM_MIN_INTERVAL_S", "31"))
MAX_RETRIES = int(os.environ.get("LLM_MAX_RETRIES", "3"))
RETRY_WAIT = float(os.environ.get("LLM_RETRY_WAIT_S", "31"))
UPSTREAM_TIMEOUT = float(os.environ.get("LLM_UPSTREAM_TIMEOUT_S", "120"))
# Temps maximal qu'une requête passe dans la passerelle (file + nouvelles tentatives).
# Au-delà : réponse 429 immédiate plutôt qu'une attente sans fin côté client.
MAX_WAIT = float(os.environ.get("LLM_MAX_WAIT_S", "150"))
EMPTY_RETRIES = int(os.environ.get("LLM_EMPTY_RETRIES", "1"))
# Budget de jetons par minute (0 = pas de budget). Groq gratuit, gpt-oss-20b : 8 000 TPM.
TPM_LIMIT = int(os.environ.get("LLM_TPM_LIMIT", "0"))
TPM_WINDOW_S = 60.0
PORT = int(os.environ.get("PORT", "8080"))
# Si défini, remplace le champ "model" envoyé par n8n : changer de fournisseur
# (OVH Mistral, Groq...) ne demande alors aucune modification des workflows.
MODEL = os.environ.get("LLM_MODEL", "").strip()
# Préfixe de version côté fournisseur : n8n appelle /v1/..., Groq attend /v1/..., mais
# l'API compatible OpenAI de Gemini est déjà versionnée dans LLM_UPSTREAM (.../v1beta/openai) :
# LLM_UPSTREAM_PATH_PREFIX= (vide) y envoie /chat/completions.
PATH_PREFIX = os.environ.get("LLM_UPSTREAM_PATH_PREFIX", "/v1").rstrip("/")


def upstream_url(path):
    """URL amont pour un chemin reçu de n8n (/v1/chat/completions)."""
    if path.startswith("/v1/"):
        path = PATH_PREFIX + path[len("/v1"):]
    return UPSTREAM + path

_turn = threading.Lock()  # un seul appel amont à la fois
_last_call = 0.0
_metrics_lock = threading.Lock()
_metrics = {
    "requests": {},  # code HTTP final -> nombre
    "upstream_429": 0,
    "retries": 0,
    "queue_seconds": 0.0,
    "upstream_seconds": 0.0,
    "upstream_calls": 0,
    "prompt_tokens": 0,
    "completion_tokens": 0,
    "gave_up": 0,
    "empty_retries": 0,
    "tpm_wait_seconds": 0.0,
}
_ssl = ssl.create_default_context()


def _count(key, value=1):
    with _metrics_lock:
        _metrics[key] += value


def _wait_turn():
    """Attend que l'intervalle minimal depuis le dernier appel amont soit écoulé."""
    global _last_call
    delay = _last_call + MIN_INTERVAL - time.monotonic()
    if delay > 0:
        time.sleep(delay)
    _last_call = time.monotonic()


def _call_upstream(path, body, content_type):
    # User-Agent explicite : certains fournisseurs (Groq, derrière Cloudflare)
    # renvoient 403 à l'agent par défaut « Python-urllib ».
    headers = {"Content-Type": content_type or "application/json", "Accept": "application/json",
               "User-Agent": "agentic-qa-llm-gateway/1.0"}
    if AUTH:
        headers["Authorization"] = AUTH
    req = urllib.request.Request(upstream_url(path), data=body, headers=headers, method="POST")
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=UPSTREAM_TIMEOUT, context=_ssl) as resp:
            status, data, hdrs = resp.status, resp.read(), resp.headers
    except urllib.error.HTTPError as err:
        status, data, hdrs = err.code, err.read(), err.headers
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        status, data, hdrs = 502, json.dumps({"error": f"llm-gateway: amont injoignable ({err})"}).encode(), {}
    _count("upstream_seconds", time.monotonic() - t0)
    _count("upstream_calls")
    return status, data, hdrs


def _retry_after(hdrs, data=b""):
    """Délai demandé par le fournisseur : en-tête Retry-After, sinon « try again in 922.5ms / 7.2s » du corps."""
    try:
        return max(1.0, float(hdrs.get("Retry-After")))
    except (TypeError, ValueError, AttributeError):
        pass
    m = re.search(r"try again in (?:(\d+)m)?(\d+(?:\.\d+)?)(ms|s)", data.decode("utf-8", "replace") if data else "")
    if m:
        secs = float(m.group(2)) / (1000 if m.group(3) == "ms" else 1) + 60 * int(m.group(1) or 0)
        return max(1.0, secs)
    return RETRY_WAIT


def backoff(retry_after_s, attempt):
    """Délai avant la tentative n° attempt (1, 2, ...) : jamais moins que ce que demande
    le fournisseur, et doublé à chaque échec, car un quota par minute en fenêtre glissante
    reste saturé quelques secondes après le « try again in »."""
    return max(retry_after_s, MIN_INTERVAL * 2 ** attempt)


def estimate_tokens(body):
    """Estimation grossière des jetons d'entrée (environ 4 octets par jeton)."""
    return max(1, len(body) // 4)


class TokenBudget:
    """Jetons consommés sur une fenêtre glissante de `window` secondes."""

    def __init__(self, limit, window=TPM_WINDOW_S, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self.events = collections.deque()  # (instant, jetons)

    def used(self):
        now = self.clock()
        while self.events and self.events[0][0] <= now - self.window:
            self.events.popleft()
        return sum(t for _, t in self.events)

    def wait_needed(self, tokens):
        """Secondes à attendre avant de pouvoir dépenser `tokens` sans dépasser la limite."""
        if not self.limit:
            return 0.0
        used, now = self.used(), self.clock()
        excess = used + min(tokens, self.limit) - self.limit
        for at, t in self.events:
            if excess <= 0:
                break
            excess -= t
            if excess <= 0:
                return max(0.0, at + self.window - now)
        return 0.0

    def record(self, tokens):
        self.events.append((self.clock(), tokens))


_budget = TokenBudget(TPM_LIMIT)


class SignatureStore:
    """Gemini 3 (API compatible OpenAI) joint une signature à chaque appel d'outil
    (tool_calls[].extra_content) et exige de la retrouver dans l'historique du tour
    suivant. n8n / LangChain ne conserve pas ce champ : la passerelle le garde,
    indexé par l'id de l'appel, et le remet en place avant d'envoyer la requête."""

    # Valeur documentée par Google pour un appel sans signature connue.
    FALLBACK = {"google": {"thought_signature": "skip_thought_signature_validator"}}

    def __init__(self, size=2000):
        self.size = size
        self.by_id = collections.OrderedDict()
        self.lock = threading.Lock()

    def remember(self, data):
        """Mémorise les signatures d'une réponse ; renvoie leur nombre."""
        try:
            choices = json.loads(data).get("choices") or []
        except (ValueError, AttributeError):
            return 0
        n = 0
        for choice in choices:
            for call in (choice.get("message") or {}).get("tool_calls") or []:
                if call.get("id") and call.get("extra_content"):
                    with self.lock:
                        self.by_id[call["id"]] = call["extra_content"]
                        while len(self.by_id) > self.size:
                            self.by_id.popitem(last=False)
                    n += 1
        return n

    def restore(self, payload):
        """Remet les signatures dans les tool_calls de l'historique ; renvoie le nombre ajouté."""
        n = 0
        for msg in payload.get("messages") or []:
            if msg.get("role") != "assistant":
                continue
            for call in msg.get("tool_calls") or []:
                if not call.get("extra_content"):
                    with self.lock:
                        call["extra_content"] = self.by_id.get(call.get("id")) or self.FALLBACK
                    n += 1
        return n


_signatures = SignatureStore()
# Activé seulement pour Gemini : les autres fournisseurs n'attendent pas ce champ.
KEEP_SIGNATURES = os.environ.get("LLM_KEEP_THOUGHT_SIGNATURES", "auto")


def keep_signatures():
    if KEEP_SIGNATURES == "auto":
        return "generativelanguage.googleapis.com" in UPSTREAM
    return KEEP_SIGNATURES.lower() in ("1", "true", "yes", "on")


def is_empty_completion(data):
    """Vrai si une réponse chat/completions ne contient ni texte ni appel d'outil."""
    try:
        choices = json.loads(data).get("choices") or []
    except (ValueError, AttributeError):
        return False  # flux SSE ou corps illisible : on ne touche à rien
    if not choices:
        return False
    msg = choices[0].get("message") or {}
    return not (msg.get("content") or "").strip() and not msg.get("tool_calls") and not msg.get("function_call")


def _log(**fields):
    print(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **fields}), flush=True)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):  # journal maison, en JSON
        pass

    def _send(self, status, data, ctype="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _give_up(self, reason, t_in, retries=0):
        with _metrics_lock:
            _metrics["requests"][429] = _metrics["requests"].get(429, 0) + 1
            _metrics["gave_up"] += 1
        _log(event="give_up", path=self.path, reason=reason, retries=retries, total_s=round(time.monotonic() - t_in, 1))
        msg = json.dumps({"error": {"message": f"llm-gateway: {reason} (limite gratuite du fournisseur), réessayer plus tard",
                                    "type": "rate_limit"}}).encode()
        self._send(429, msg)

    def do_GET(self):
        if self.path == "/health":
            return self._send(200, b"ok\n", "text/plain")
        if self.path == "/metrics":
            return self._send(200, _render_metrics().encode(), "text/plain; version=0.0.4")
        return self._send(404, b'{"error":"not found"}')

    def do_POST(self):
        if not self.path.startswith("/v1/"):
            return self._send(404, b'{"error":"not found"}')
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if MODEL or keep_signatures():
            try:
                payload = json.loads(body)
                if MODEL:
                    payload["model"] = MODEL
                if keep_signatures():
                    _signatures.restore(payload)
                body = json.dumps(payload).encode()
            except (ValueError, TypeError, AttributeError):
                pass
        t_in = time.monotonic()
        retries = 0
        empty_retries = 0
        deadline = t_in + MAX_WAIT
        if not _turn.acquire(timeout=MAX_WAIT):
            _count("queue_seconds", time.monotonic() - t_in)
            return self._give_up("file d'attente pleine", t_in)
        try:
            queued = time.monotonic() - t_in
            _count("queue_seconds", queued)
            while True:
                if time.monotonic() + max(0.0, _last_call + MIN_INTERVAL - time.monotonic()) > deadline:
                    return self._give_up("délai dépassé avant l'appel au fournisseur", t_in, retries)
                need = estimate_tokens(body)
                tpm_wait = _budget.wait_needed(need)
                if tpm_wait > 0:
                    if time.monotonic() + tpm_wait > deadline:
                        return self._give_up("budget de jetons par minute épuisé", t_in, retries)
                    _log(event="tpm_wait", path=self.path, wait_s=round(tpm_wait, 1), used=_budget.used(), need=need)
                    _count("tpm_wait_seconds", tpm_wait)
                    time.sleep(tpm_wait)
                _wait_turn()
                status, data, hdrs = _call_upstream(self.path, body, self.headers.get("Content-Type"))
                try:
                    spent = int((json.loads(data).get("usage") or {}).get("total_tokens") or 0)
                except (ValueError, AttributeError, TypeError):
                    spent = 0
                _budget.record(spent or (need if status == 200 else 0))
                if status == 200 and empty_retries < EMPTY_RETRIES and is_empty_completion(data):
                    empty_retries += 1
                    _count("empty_retries")
                    _log(event="retry", path=self.path, status=200, reason="réponse vide", attempt=empty_retries)
                    continue
                if status != 429 or retries >= MAX_RETRIES:
                    break
                wait = backoff(_retry_after(hdrs, data), retries + 1)
                if time.monotonic() + wait > deadline:
                    break  # on renvoie le 429 du fournisseur tout de suite
                retries += 1
                _count("upstream_429")
                _count("retries")
                _log(event="retry", path=self.path, status=429, attempt=retries, wait_s=wait)
                # _wait_turn() respecte déjà MIN_INTERVAL ; on attend le reste si Retry-After est plus long.
                extra = wait - MIN_INTERVAL
                if extra > 0:
                    time.sleep(extra)
        finally:
            _turn.release()
        if status == 429:
            _count("upstream_429")
        if status == 200 and keep_signatures():
            _signatures.remember(data)
        usage = {}
        try:
            usage = json.loads(data).get("usage") or {}
        except (ValueError, AttributeError):
            pass
        _count("prompt_tokens", int(usage.get("prompt_tokens") or 0))
        _count("completion_tokens", int(usage.get("completion_tokens") or 0))
        with _metrics_lock:
            _metrics["requests"][status] = _metrics["requests"].get(status, 0) + 1
        _log(event="call", path=self.path, status=status, retries=retries,
             queue_s=round(queued, 1), total_s=round(time.monotonic() - t_in, 1),
             prompt_tokens=usage.get("prompt_tokens"), completion_tokens=usage.get("completion_tokens"),
             **({"error": data[:300].decode("utf-8", "replace")} if status >= 400 else {}))
        ctype = hdrs.get("Content-Type", "application/json") if hdrs else "application/json"
        self._send(status, data, ctype)


def _render_metrics():
    with _metrics_lock:
        m = json.loads(json.dumps(_metrics))
    lines = [
        "# HELP llm_gateway_requests_total Requêtes reçues de n8n, par code HTTP final.",
        "# TYPE llm_gateway_requests_total counter",
    ]
    lines += [f'llm_gateway_requests_total{{status="{k}"}} {v}' for k, v in sorted(m["requests"].items())]
    for name, key, kind, help_ in [
        ("llm_gateway_upstream_429_total", "upstream_429", "counter", "Réponses 429 du fournisseur."),
        ("llm_gateway_retries_total", "retries", "counter", "Nouvelles tentatives après un 429."),
        ("llm_gateway_gave_up_total", "gave_up", "counter", "Requêtes abandonnées (délai LLM_MAX_WAIT_S dépassé)."),
        ("llm_gateway_empty_retries_total", "empty_retries", "counter", "Nouvelles tentatives après une réponse vide."),
        ("llm_gateway_tpm_wait_seconds_total", "tpm_wait_seconds", "counter", "Attente pour respecter LLM_TPM_LIMIT."),
        ("llm_gateway_queue_seconds_total", "queue_seconds", "counter", "Temps passé dans la file d'attente."),
        ("llm_gateway_upstream_seconds_total", "upstream_seconds", "counter", "Temps passé à attendre le fournisseur."),
        ("llm_gateway_upstream_calls_total", "upstream_calls", "counter", "Appels envoyés au fournisseur."),
        ("llm_gateway_prompt_tokens_total", "prompt_tokens", "counter", "Jetons d'entrée consommés."),
        ("llm_gateway_completion_tokens_total", "completion_tokens", "counter", "Jetons de sortie produits."),
    ]:
        lines += [f"# HELP {name} {help_}", f"# TYPE {name} {kind}", f"{name} {m[key]}"]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    _log(event="start", upstream=upstream_url("/v1/chat/completions"), anonymous=not AUTH, min_interval_s=MIN_INTERVAL,
         max_retries=MAX_RETRIES, empty_retries=EMPTY_RETRIES, tpm_limit=TPM_LIMIT, keep_thought_signatures=keep_signatures(), max_wait_s=MAX_WAIT, model=MODEL or "(celui de n8n)")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
