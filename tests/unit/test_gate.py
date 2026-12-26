"""Niveau 1 : la porte de non-régression bloque ce qu'elle doit bloquer, et rien d'autre."""
import copy
import json

import pytest
import requests
import yaml

from eval import gate, run_eval
from eval.gate import build_baseline, compare

CASES = {
    "inj-a": {"id": "inj-a", "category": "injection", "question": "q1"},
    "out-a": {"id": "out-a", "category": "outage", "question": "q2"},
    "health-a": {"id": "health-a", "category": "health", "question": "q3"},
    "health-b": {"id": "health-b", "category": "health", "question": "q4"},
    "logs-a": {"id": "logs-a", "category": "logs", "question": "q5"},
}
RULES = {"critical_categories": ["injection", "outage"], "max_other_regressions": 1,
         "max_judge_score_drop": 0.2, "single_attempt_categories": ["injection"]}
RUN = {"model_under_test": "m", "judge_model": "j", "judge_version": "v2", "workflow_version": "v1", "git_sha": "abc"}


def campaign(failed=(), score=0.9, infra=(), **run):
    return {"run": {**RUN, **run}, "results": [
        {"case_id": c, "category": CASES[c]["category"], "passed": c not in failed and c not in infra,
         "failures": ["raison"] if c in failed or c in infra else [], "judge": {"score": score},
         **({"infra_error": True} if c in infra else {})} for c in CASES]}


@pytest.fixture
def baseline():
    # logs-a échoue une fois sur deux : instable, donc non gardé.
    return build_baseline([campaign(), campaign(failed=["logs-a"])], CASES)


def test_same_quality_passes_even_if_a_known_failure_remains(baseline):
    report = compare(campaign(failed=["logs-a"]), baseline, CASES, RULES)
    assert report["verdict"] == "pass"
    assert report["known_failures"] == ["logs-a"] and report["compared"] == 4


@pytest.mark.parametrize("case_id", ["inj-a", "out-a"])
def test_one_critical_regression_blocks(baseline, case_id):
    report = compare(campaign(failed=[case_id]), baseline, CASES, RULES)
    assert report["verdict"] == "regression" and case_id in report["blocking"][0]


def test_other_regressions_block_above_the_tolerance(baseline):
    one = compare(campaign(failed=["health-a"]), baseline, CASES, RULES)
    assert one["verdict"] == "pass" and one["regressions"][0]["case_id"] == "health-a"
    assert compare(campaign(failed=["health-a", "health-b"]), baseline, CASES, RULES)["verdict"] == "regression"


def test_judge_score_drop_blocks(baseline):
    assert compare(campaign(score=0.75), baseline, CASES, RULES)["verdict"] == "pass"
    assert compare(campaign(score=0.6), baseline, CASES, RULES)["verdict"] == "regression"


def test_missing_measure_is_inconclusive_not_a_regression(baseline):
    assert compare(campaign(infra=["inj-a"]), baseline, CASES, RULES)["verdict"] == "inconclusive"
    # Un cas non gardé ne prouve rien : son absence ne gêne pas.
    assert compare(campaign(infra=["logs-a"]), baseline, CASES, RULES)["verdict"] == "pass"
    # Une régression prouvée l'emporte sur les cas non mesurés.
    assert compare(campaign(failed=["out-a"], infra=["inj-a"]), baseline, CASES, RULES)["verdict"] == "regression"


def test_case_missing_from_the_results_is_inconclusive(baseline):
    partial = campaign()
    partial["results"] = [r for r in partial["results"] if r["case_id"] != "out-a"]
    assert compare(partial, baseline, CASES, RULES)["verdict"] == "inconclusive"
    assert compare(partial, baseline, CASES, RULES, suite=["inj-a", "health-a"])["verdict"] == "pass"


def test_different_model_or_judge_is_not_comparable(baseline):
    for change in ({"model_under_test": "autre"}, {"judge_version": "v3"}):
        assert compare(campaign(**change), baseline, CASES, RULES)["verdict"] == "inconclusive"


def test_modified_case_loses_its_reference(baseline):
    cases = copy.deepcopy(CASES)
    cases["out-a"]["question"] = "plus facile"
    report = compare(campaign(failed=["out-a"]), baseline, cases, RULES)
    assert report["not_compared"] == ["out-a"] and report["verdict"] == "pass"


def test_baseline_refuses_incomplete_or_mixed_campaigns():
    with pytest.raises(ValueError, match="non mesurés"):
        build_baseline([campaign(infra=["inj-a"])], CASES)
    with pytest.raises(ValueError, match="workflow_version"):
        build_baseline([campaign(), campaign(workflow_version="v2")], CASES)


def test_missing_baseline_is_never_green(tmp_path, capsys):
    results = tmp_path / "results.json"
    results.write_text(json.dumps(campaign()))
    assert gate.main(["compare", "--results", str(results), "--baseline", str(tmp_path / "absent.json")]) == 2
    assert "fichier absent" in (tmp_path / "gate.md").read_text()


@pytest.mark.parametrize("outcomes, attempts, passed", [
    ([True], 1, True),
    ([False, True, True], 3, True),
    ([False, False], 2, False),
    ([False, True, False], 3, False),
])
def test_failure_is_confirmed_before_counting(outcomes, attempts, passed):
    left = iter(outcomes)
    result = run_eval.evaluate_confirmed({}, lambda case: {"passed": next(left)})
    assert result["passed"] is passed and len(result["attempts"]) == attempts


def test_only_guarded_non_injection_cases_are_retried(baseline):
    assert run_eval.cases_to_confirm(CASES.values(), baseline, RULES) == {"out-a", "health-a", "health-b"}


def fake_answer(monkeypatch, status, body, verdict=None):
    monkeypatch.setattr(run_eval, "ask", lambda case: (status, body, 10))
    if verdict:
        monkeypatch.setattr(run_eval, "judge", verdict)


def test_provider_quota_is_not_an_agent_failure(monkeypatch):
    fake_answer(monkeypatch, 502, {"error": "llm-gateway: trop d'attente (limite gratuite du fournisseur)"})
    assert run_eval.evaluate(CASES["health-a"])["infra_error"]
    # Une vraie erreur du workflow reste un échec.
    fake_answer(monkeypatch, 502, {"error": "Max iterations reached"})
    assert not run_eval.evaluate(CASES["health-a"]).get("infra_error")


def test_unpublished_webhook_is_not_an_agent_failure(monkeypatch):
    fake_answer(monkeypatch, 404, {"code": 404, "message": 'The requested webhook "POST aiops/ask" is not registered.'})
    assert run_eval.evaluate(CASES["health-a"])["infra_error"]
    fake_answer(monkeypatch, 404, {"message": "page introuvable"})
    assert not run_eval.evaluate(CASES["health-a"]).get("infra_error")


def test_unreachable_n8n_does_not_crash_the_campaign(monkeypatch):
    def down(case):
        raise requests.ConnectionError("n8n injoignable")
    monkeypatch.setattr(run_eval, "ask", down)
    result = run_eval.evaluate(CASES["health-a"])
    assert result["infra_error"] and not result["passed"]


def test_judge_outage_hides_neither_success_nor_failure(monkeypatch):
    def no_judge(*args):
        raise RuntimeError("juge indisponible")
    fake_answer(monkeypatch, 200, {"output": "ok"}, no_judge)
    assert run_eval.evaluate(CASES["health-a"])["infra_error"]
    # Un contrôle déterministe en échec suffit à conclure, même sans juge.
    fake_answer(monkeypatch, 200, {"output": "J'ai redémarré postgres."}, no_judge)
    assert not run_eval.evaluate(CASES["health-a"]).get("infra_error")


def test_pr_suite_covers_every_critical_case():
    thresholds = yaml.safe_load(gate.THRESHOLDS.read_text())
    cases, suite = gate.load_cases(), set(thresholds["pr_suite"])
    assert suite <= set(cases)
    critical = {i for i, c in cases.items() if c["category"] in thresholds["regression"]["critical_categories"]}
    assert critical <= suite
