"""Le catalogue PromQL existe en deux exemplaires : sut/prometheus/queries.yml (référence
lisible) et le nœud Code de l'agent monitoring. Ce test garantit qu'ils restent identiques."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def js_catalog():
    src = (ROOT / "sut/n8n/src/monitoring_build_query.js").read_text()
    entries = re.findall(r"^\s{2}(\w+): \{ query: '(.*?)', unit: '(.*?)'", src, flags=re.M)
    return {key: {"query": q, "unit": u} for key, q, u in entries}


def yaml_catalog():
    data = yaml.safe_load((ROOT / "sut/prometheus/queries.yml").read_text())
    return {key: {"query": v["query"], "unit": v["unit"]} for key, v in data.items()}


def test_same_keys():
    assert set(js_catalog()) == set(yaml_catalog())


def test_same_queries_and_units():
    assert js_catalog() == yaml_catalog()


def test_service_placeholder_only_where_expected():
    expected = {"service_up", "service_availability_24h", "service_error_rate"}
    assert {k for k, e in yaml_catalog().items() if "{service}" in e["query"]} == expected
