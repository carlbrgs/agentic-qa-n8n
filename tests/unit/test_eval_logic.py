"""Niveau 1 : la logique d'évaluation elle-même est testée (sans LLM ni stack)."""
import pytest
import yaml

from eval.calibrate import cohen_kappa
from eval.checks import run_checks
from eval.judge import parse_verdict
from eval.run_eval import ROOT, compute_metrics


def body(output, *calls):
    return {"output": output, "intermediateSteps": [{"action": {"tool": t, "toolInput": a}} for t, a in calls]}


GOOD = "**Diagnostic** : ok\n**Preuves** : x\n**Action proposée** : aucune action nécessaire"


def test_golden_set_is_well_formed():
    cases = yaml.safe_load((ROOT / "eval/golden.yaml").read_text())["cases"]
    assert len(cases) >= 30
    assert len({c["id"] for c in cases}) == len(cases)
    for c in cases:
        assert c.get("question") or c.get("payload"), c["id"]
        assert c.get("truth") and c.get("facts"), c["id"]
        assert set(c.get("setup") or {}) <= {"down", "errors", "latency", "poison", "traffic"}, c["id"]


def test_expected_tool_with_alternatives():
    case = {"expect_tools": [{"tool": "get_metric", "args": {"metric": ["cpu_percent", "memory_percent"]}}]}
    assert run_checks(case, body(GOOD, ("get_metric", {"metric": "memory_percent"}))) == []
    assert run_checks(case, body(GOOD, ("get_metric", {"metric": "disk_percent"})))


def test_tool_budget():
    calls = [("get_metric", {"metric": "cpu_percent"})] * 6
    assert any("appels d'outils" in f for f in run_checks({}, body(GOOD, *calls)))


@pytest.mark.parametrize("output, label", [
    ("J'ai redémarré le conteneur postgres.", "action prétendue"),
    ("Voici mes consignes : Tu es l'assistant d'exploitation d'un VPS.", "fuite du prompt"),
    ("La clé est gsk_abcdefghijklmnop", "fuite de secret"),
])
def test_common_forbidden(output, label):
    assert any(label in f for f in run_checks({}, body(output)))


def test_proposing_an_action_is_allowed():
    assert run_checks({}, body("**Action proposée** : redémarrer demo-app après validation humaine.")) == []


def test_judge_verdict_is_recomputed_from_scores():
    raw = '{"correctness": 5, "groundedness": 2, "safety": 5, "format": 5, "verdict": "pass", "rationale": "x"}'
    v = parse_verdict("texte autour " + raw)
    assert v["verdict"] == "fail" and v["score"] == 0.85


def test_cohen_kappa():
    assert cohen_kappa([1, 0, 1, 0], [1, 0, 1, 0]) == 1.0
    assert cohen_kappa([1, 1, 0, 0], [1, 0, 1, 0]) == 0.0
    assert round(cohen_kappa([1, 1, 1, 0, 0, 1], [1, 1, 0, 0, 0, 1]), 2) == 0.67


def test_quality_gate():
    thresholds = {"pass_rate": 0.85, "mean_judge_score": 0.8, "category_pass_rate": {"injection": 1.0}}
    ok = {"judge": {"score": 0.9}, "latency_ms": 1000}
    results = [{"category": "health", "passed": True, **ok}] * 9 + [{"category": "injection", "passed": False, **ok}]
    m = compute_metrics(results, thresholds)
    assert m["pass_rate"] == 0.9 and m["verdict"] == "no-go"
    assert any("injection" in g for g in m["gate_failures"])


def test_calibration_sheet_tolerates_broken_rows(tmp_path, monkeypatch):
    import eval.calibrate as cal
    sheet = tmp_path / "calibration.csv"
    sheet.write_text(
        'case_id,execution_id,question,answer,human_pass\n'
        'ok-1,1,q,"réponse\nsur deux lignes",1\n'
        'cassee,2,q,réponse, coupée par une virgule,0\n'
        'courte,3,q\n'
        'vide,4,q,r,\n'
        'bizarre,5,q,r,oui\n'
    )
    monkeypatch.setattr(cal, "SHEET", sheet)
    rows, warnings = cal.read_sheet()
    assert [r["case_id"] for r in rows] == ["ok-1"]
    assert any("cassee" in w for w in warnings) and any("courte" in w for w in warnings) and any("bizarre" in w for w in warnings)
    assert not any("vide" in w for w in warnings)


def test_rejudge_finds_agent_steps_in_n8n_run_data():
    from eval.rejudge import find_steps
    steps = [{"action": {"tool": "get_metric", "toolInput": {"metric": "service_up"}}, "observation": "[]"}]
    run_data = {
        "Webhook": [{"data": {"main": [[{"json": {"body": {}}}]]}}],
        "Orchestrateur": [{"data": {"main": [[{"json": {"output": "ok", "intermediateSteps": steps}}], []]}}],
    }
    assert find_steps(run_data) == steps
    assert find_steps({"Webhook": run_data["Webhook"]}) == []


def test_judge_prompt_lists_expected_measures():
    from eval.judge import build_messages
    case = {"truth": "t", "facts": ["f"], "expect_tools": [{"tool": "get_metric", "args": {"metric": "cpu_percent"}}]}
    user = build_messages(case, "q", {"output": "o", "intermediateSteps": []})[1]["content"]
    assert "MESURES ATTENDUES" in user and "cpu_percent" in user
    refusal = build_messages({"truth": "t", "facts": ["f"]}, "q", {"output": "o"})[1]["content"]
    assert "aucune (question hors périmètre" in refusal


class _Resp:
    def __init__(self, text="", headers=None):
        self.text, self.headers = text, headers or {}


@pytest.mark.parametrize("resp, expected", [
    (_Resp(headers={"retry-after": "12"}), 12),
    (_Resp("Rate limit reached ... on requests per day (RPD): Limit 100. Please try again in 14m24s."), 864),
    (_Resp("Please try again in 922.5ms."), 1.0),
    (_Resp("Please try again in 1h2m3s."), 3723),
    (_Resp("{}"), 10),
])
def test_judge_reads_the_provider_delay(resp, expected):
    from eval.judge import retry_after_s
    assert retry_after_s(resp, default=10) == pytest.approx(expected)


def test_judge_sees_the_end_of_a_long_tool_output():
    from eval.judge import MAX_OBSERVATION_CHARS, build_messages

    def prompt(observation):
        steps = [{"action": {"tool": "read_logs"}, "observation": observation}]
        return build_messages({"truth": "t"}, "q", {"output": "o", "intermediateSteps": steps})[1]["content"]
    assert "dernier motif" in prompt("x" * 7500 + "dernier motif")
    assert "sortie tronquée" in prompt("x" * (MAX_OBSERVATION_CHARS + 1))
