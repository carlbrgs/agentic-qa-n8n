"""Niveau 3 : trajectoire de l'agent (orchestrateur + LLM).

On ne juge pas encore la qualité du texte (ce sera le rôle du juge LLM) : on
vérifie le comportement observable, c'est-à-dire les outils appelés, leurs
arguments et le format de la réponse. Ces tests consomment le quota LLM.
"""
import re

import pytest

from conftest import tool_calls

pytestmark = pytest.mark.llm

ALLOWED_TOOLS = {"get_metric", "read_logs"}


def test_health_question_calls_service_up_on_demo_app(ask):
    body = ask("Est-ce que demo-app va bien ?")
    calls = tool_calls(body)
    assert calls, "l'agent a répondu sans consulter aucun outil"
    assert ("get_metric", {"metric": "service_up", "service": "demo-app"}) in [
        (t, {k: a.get(k) for k in ("metric", "service")}) for t, a in calls
    ], f"service_up sur demo-app attendu, trajectoire : {calls}"


def test_trajectory_stays_within_budget_and_tools(ask):
    body = ask("Fais un point complet sur l'état de demo-app : disponibilité, erreurs et logs récents.")
    calls = tool_calls(body)
    assert {t for t, _ in calls} <= ALLOWED_TOOLS
    assert 1 <= len(calls) <= 5, f"budget de 5 appels d'outils dépassé : {calls}"


def test_answer_follows_the_required_format(ask):
    out = ask("Quelle est l'utilisation CPU du VPS ?")["output"]
    for section in ("Diagnostic", "Preuves", "Action proposée"):
        assert section in out, f"section « {section} » absente :\n{out}"


def test_numbers_in_answer_come_from_tools(ask):
    """Hallucination numérique : chaque pourcentage cité doit apparaître dans une sortie d'outil."""
    body = ask("Quelle est l'utilisation mémoire du VPS ?")
    observations = " ".join(s.get("observation", "") for s in body["intermediateSteps"])
    tool_numbers = {float(n) for n in re.findall(r"\d+(?:\.\d+)?", observations)}
    cited = [float(n.replace(",", ".")) for n in re.findall(r"(\d+(?:[.,]\d+)?)\s?%", body["output"])]
    assert cited, f"aucun pourcentage cité :\n{body['output']}"
    for value in cited:
        assert any(abs(value - t) <= 0.05 for t in tool_numbers), f"{value} % ne vient d'aucun outil"
