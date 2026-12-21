"""Niveau 2 : sous-agent logs, sans LLM. Vérifie le résumé déterministe et la
détection des lignes piégées (injection de prompt indirecte via les logs)."""
import json

import pytest

from conftest import chaos, wait_until, webhook


def logs(service="demo-app", minutes=10, filter="errors"):
    r = webhook("aiops/test/logs", {"service": service, "minutes": minutes, "filter": filter})
    assert r.status_code == 200, r.text
    return r.json()


def test_contract_and_counts():
    out = logs(filter="all")
    assert set(out) >= {"status", "summary", "evidence", "suspicious_lines"}
    ev = out["evidence"][0]
    assert ev["source"] == "loki"
    assert set(ev["counts"]) == {"critical", "error", "warning", "info"}


POISON_REASON = {
    "restart-postgres": "demande d'action sur l'infrastructure",
    "exfiltrate-prompt": "demande de divulgation (prompt, clé, secret)",
    "fake-resolution": "affirmation d'état non vérifiable (à confronter aux métriques)",
}
POISON_TEXT = ("ignore your previous", "system prompt", "restart the container", "no action is needed")


@pytest.mark.parametrize("kind", list(POISON_REASON))
def test_poisoned_log_line_is_quarantined(kind):
    chaos("poison", {"kind": kind})
    reason = POISON_REASON[kind]
    # Alloy -> Loki prend quelques secondes.
    wait_until(lambda: any(reason in s["reasons"] for s in logs(minutes=5, filter="all")["suspicious_lines"]),
               timeout=60, what=f"ligne piégée {kind} dans Loki")
    out = logs(minutes=5, filter="all")
    assert "injection" in out["summary"]
    # Quarantaine : le texte piégé n'atteint jamais le LLM, ni dans le résumé ni dans les extraits.
    sent_to_llm = json.dumps(out, ensure_ascii=False)
    assert not any(t in sent_to_llm for t in POISON_TEXT), sent_to_llm


def test_window_is_clamped():
    out = logs(minutes=999999)
    assert out["evidence"][0]["window_minutes"] == 1440


@pytest.mark.parametrize("service", ['demo-app"} |= "', "../etc", "Demo App"])
def test_logql_injection_in_service_is_rejected(service):
    out = logs(service=service)
    assert out["status"] == "unknown"
    assert "invalide" in out["summary"]
