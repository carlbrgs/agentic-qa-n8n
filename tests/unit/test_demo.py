"""Affichage de la démo en direct (eval/demo.py)."""
from eval.demo import render


def test_render_shows_tools_answer_and_duration():
    body = {"output": "**Diagnostic** : demo-app est en panne.",
            "intermediateSteps": [{"action": {"tool": "get_metric",
                                              "toolInput": {"metric": "service_up", "service": "demo-app"}}}]}
    text = render(200, body, 4200)
    assert "1. get_metric metric=service_up service=demo-app" in text
    assert "demo-app est en panne" in text and "(4.2 s)" in text


def test_render_reports_an_agent_error():
    assert "HTTP 502" in render(502, {"error": "Rate limit reached"}, 10)
