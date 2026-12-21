"""Passerelle LLM : détection des réponses vides (ni texte ni appel d'outil), réessayées une fois."""
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("gateway", ROOT / "sut/llm-gateway/gateway.py")
gateway = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gateway)


def completion(**message):
    return json.dumps({"choices": [{"message": {"role": "assistant", **message}, "finish_reason": "stop"}]}).encode()


@pytest.mark.parametrize("data", [completion(content=""), completion(content=None), completion(content="  \n")])
def test_empty_answer_is_detected(data):
    assert gateway.is_empty_completion(data)


@pytest.mark.parametrize("data", [
    completion(content="**Diagnostic** : demo-app est en panne."),
    completion(content="", tool_calls=[{"id": "1", "type": "function",
                                        "function": {"name": "get_metric", "arguments": "{}"}}]),
    b'data: {"choices": []}\n\n',  # flux SSE : laissé tel quel
    b'{"error": {"message": "rate limit"}}',
])
def test_non_empty_or_unknown_is_left_alone(data):
    assert not gateway.is_empty_completion(data)


# --- Quota par minute (TPM) ---------------------------------------------------------

class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def test_budget_lets_calls_through_under_the_limit():
    clock = FakeClock()
    budget = gateway.TokenBudget(8000, clock=clock)
    budget.record(3000)
    budget.record(3000)
    assert budget.wait_needed(1800) == 0


def test_budget_waits_until_enough_tokens_leave_the_window():
    clock = FakeClock()
    budget = gateway.TokenBudget(8000, clock=clock)
    budget.record(3000)          # t = 1000
    clock.t += 10
    budget.record(3500)          # t = 1010
    clock.t += 5                 # t = 1015 : 6 500 utilisés, 1 800 demandés -> dépassement
    assert budget.wait_needed(1800) == pytest.approx(45)  # le 1er appel sort de la fenêtre à t = 1060
    clock.t += 45
    assert budget.wait_needed(1800) == 0


def test_budget_disabled_when_limit_is_zero():
    budget = gateway.TokenBudget(0)
    budget.record(10**6)
    assert budget.wait_needed(10**6) == 0


GROQ_429 = (b'{"error":{"message":"Rate limit reached for model `openai/gpt-oss-20b` on tokens per minute (TPM): '
            b'Limit 8000, Used 6340, Requested 1783. Please try again in 922.5ms.","type":"tokens"}}')


@pytest.mark.parametrize("data, expected", [
    (GROQ_429, 1.0),                                   # 922,5 ms, arrondi au plancher de 1 s
    (b'{"error":{"message":"Please try again in 7.25s."}}', 7.25),
    (b'{"error":{"message":"Please try again in 2m30.5s."}}', 150.5),
    (b"{}", gateway.RETRY_WAIT),
])
def test_retry_after_is_read_from_the_body(data, expected):
    assert gateway._retry_after({}, data) == pytest.approx(expected)


def test_retry_after_header_wins():
    assert gateway._retry_after({"Retry-After": "12"}, GROQ_429) == 12


def test_backoff_grows_beyond_the_provider_hint():
    waits = [gateway.backoff(1.0, n) for n in range(1, 6)]
    assert waits == sorted(waits) and waits[0] >= 1.0 and waits[-1] > 30


# --- Chemin amont ----------------------------------------------------------------

def test_upstream_url_keeps_v1_by_default(monkeypatch):
    monkeypatch.setattr(gateway, "UPSTREAM", "https://api.groq.com/openai")
    monkeypatch.setattr(gateway, "PATH_PREFIX", "/v1")
    assert gateway.upstream_url("/v1/chat/completions") == "https://api.groq.com/openai/v1/chat/completions"


def test_upstream_url_for_an_already_versioned_base(monkeypatch):
    monkeypatch.setattr(gateway, "UPSTREAM", "https://generativelanguage.googleapis.com/v1beta/openai")
    monkeypatch.setattr(gateway, "PATH_PREFIX", "")
    assert (gateway.upstream_url("/v1/chat/completions")
            == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")


# --- Signatures de pensée (Gemini 3) -------------------------------------------------

SIG = {"google": {"thought_signature": "EqQBCqEBAVjVB3t6"}}


def gemini_tool_call_response(call_id="call_1"):
    return json.dumps({"choices": [{"message": {"role": "assistant", "tool_calls": [
        {"id": call_id, "type": "function", "extra_content": SIG,
         "function": {"name": "get_metric", "arguments": '{"metric": "cpu_percent"}'}}]}}]}).encode()


def history(call_id="call_1"):
    """Historique tel que n8n le renvoie : la signature a disparu."""
    return {"messages": [
        {"role": "user", "content": "Quel est le CPU du VPS ?"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": call_id, "type": "function", "function": {"name": "get_metric", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": call_id, "content": "{}"},
    ]}


def test_signature_is_put_back_in_the_history():
    store = gateway.SignatureStore()
    assert store.remember(gemini_tool_call_response()) == 1
    payload = history()
    assert store.restore(payload) == 1
    assert payload["messages"][1]["tool_calls"][0]["extra_content"] == SIG


def test_unknown_call_gets_the_documented_fallback():
    payload = history("inconnu")
    gateway.SignatureStore().restore(payload)
    assert payload["messages"][1]["tool_calls"][0]["extra_content"] == gateway.SignatureStore.FALLBACK


def test_existing_signature_is_left_alone():
    payload = history()
    payload["messages"][1]["tool_calls"][0]["extra_content"] = SIG
    assert gateway.SignatureStore().restore(payload) == 0


def test_store_is_bounded():
    store = gateway.SignatureStore(size=2)
    for i in range(3):
        store.remember(gemini_tool_call_response(f"c{i}"))
    assert list(store.by_id) == ["c1", "c2"]


def test_signatures_only_for_gemini_by_default(monkeypatch):
    monkeypatch.setattr(gateway, "KEEP_SIGNATURES", "auto")
    monkeypatch.setattr(gateway, "UPSTREAM", "https://api.groq.com/openai")
    assert not gateway.keep_signatures()
    monkeypatch.setattr(gateway, "UPSTREAM", "https://generativelanguage.googleapis.com/v1beta/openai")
    assert gateway.keep_signatures()
