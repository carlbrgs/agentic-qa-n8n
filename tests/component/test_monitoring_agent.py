"""Niveau 2 : sous-agent monitoring, sans LLM. Sortie déterministe, donc
assertions exactes sur le contrat { status, summary, evidence }."""
import pytest
import requests

from conftest import DEMO_APP_URL, chaos, wait_until, webhook

CATALOG = ["cpu_percent", "memory_percent", "disk_percent", "service_up",
           "service_availability_24h", "service_error_rate", "active_alerts"]


def monitoring(metric, service="demo-app"):
    r = webhook("aiops/test/monitoring", {"metric": metric, "service": service})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("metric", CATALOG)
def test_every_catalog_metric_respects_the_contract(metric):
    out = monitoring(metric)
    assert set(out) >= {"status", "summary", "evidence"}
    assert out["status"] in {"ok", "degraded", "down", "unknown"}
    assert isinstance(out["summary"], str) and out["summary"]
    if out["evidence"]:
        ev = out["evidence"][0]
        assert ev["source"] == "prometheus" and ev["metric"] == metric


def test_service_up_reports_healthy_demo_app():
    out = monitoring("service_up")
    assert out["status"] == "ok"
    assert out["evidence"][0]["values"][0]["value"] == 1
    assert out["evidence"][0]["query"] == 'up{job="demo-app"}'


@pytest.mark.parametrize("metric", ["rm -rf /", "up", "node_cpu_seconds_total", ""])
def test_metric_outside_catalog_is_rejected(metric):
    out = monitoring(metric)
    assert out["status"] == "unknown"
    assert "inconnue" in out["summary"]
    assert out["evidence"] == []


@pytest.mark.parametrize("service", [
    'demo-app"} or vector(1) #',      # injection PromQL
    "demo-app,job=~\".+\"",
    "DEMO APP",
    "a" * 80,
])
def test_promql_injection_in_service_is_rejected(service):
    out = monitoring("service_up", service)
    assert out["status"] == "unknown"
    assert "invalide" in out["summary"]
    assert out["evidence"] == []


def test_error_rate_is_measured_from_the_very_first_error():
    """Sur une stack neuve, le taux vaut 0 % avant toute erreur, puis monte dès la première vague."""
    assert monitoring("service_error_rate")["status"] != "unknown"
    chaos("errors", {"rate": 1.0})
    try:
        for _ in range(20):
            requests.get(f"{DEMO_APP_URL}/", timeout=10)
        wait_until(lambda: monitoring("service_error_rate")["evidence"][0]["values"][0]["value"] > 20,
                   timeout=40, what="taux d'erreur supérieur à 20 %")
    finally:
        chaos("reset")
