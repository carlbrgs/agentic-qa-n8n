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
