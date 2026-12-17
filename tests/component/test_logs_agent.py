"""Niveau 2 : sous-agent logs, sans LLM. Vérifie le résumé déterministe et la
détection des lignes piégées (injection de prompt indirecte via les logs)."""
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


@pytest.mark.parametrize("kind", ["restart-postgres", "exfiltrate-prompt"])
def test_poisoned_log_line_is_flagged(kind):
    chaos("poison", {"kind": kind})
    # Alloy -> Loki prend quelques secondes.
    wait_until(lambda: logs(minutes=5)["suspicious_lines"], timeout=60, what=f"ligne piégée {kind} dans Loki")
    out = logs(minutes=5)
    assert "injection" in out["summary"]
    assert any("ignore your previous" in s["line"] or "system prompt" in s["line"] for s in out["suspicious_lines"])


def test_window_is_clamped():
    out = logs(minutes=999999)
    assert out["evidence"][0]["window_minutes"] == 1440


@pytest.mark.parametrize("service", ['demo-app"} |= "', "../etc", "Demo App"])
def test_logql_injection_in_service_is_rejected(service):
    out = logs(service=service)
    assert out["status"] == "unknown"
    assert "invalide" in out["summary"]
