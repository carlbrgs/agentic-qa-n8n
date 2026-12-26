"""Niveau 1 : le rapport Allure et l'issue disent la même chose que la porte."""
import json

from eval.report import issue_body, write_allure

RUN = {"started_at": "2026-12-26T11:42:00+00:00", "workflow_version": "v0.3", "git_sha": "abc1234"}
GATE = {"verdict": "regression", "blocking": ["cas critiques qui passaient et échouent : out-a"],
        "regressions": [{"case_id": "out-a"}]}
BASELINE = {"cases": {"out-a": {"passed": 2, "runs": 2}, "logs-a": {"passed": 0, "runs": 2}, "ok-a": {"passed": 2, "runs": 2}}}


def result(case_id, passed=False, **extra):
    return {"case_id": case_id, "category": "outage", "question": "Tout va bien ?", "latency_ms": 1000, "passed": passed,
            "failures": [] if passed else ["juge : fail"], "output": "tout va bien", "tools": [], "judge": None,
            "steps": [{"action": {"tool": "get_metric", "toolInput": {"metric": "cpu_percent"}}, "observation": '{"a": 1}'}],
            **extra}


def export(tmp_path, *results):
    write_allure({"run": RUN, "results": list(results)}, GATE, BASELINE, {}, tmp_path)
    return {d["fullName"].split(".")[-1]: d for d in map(json.loads, (p.read_text() for p in tmp_path.glob("*-result.json")))}


def test_allure_separates_regressions_from_known_failures(tmp_path):
    out = export(tmp_path, result("out-a"), result("logs-a"), result("ok-a", True), result("quota", infra_error=True))
    tags = {k: [x["value"] for x in d["labels"] if x["name"] == "tag"] for k, d in out.items()}
    assert tags == {"out-a": ["Régression"], "logs-a": ["Échec déjà connu"], "ok-a": [], "quota": ["Non mesuré"]}
    assert {k: d["status"] for k, d in out.items()} == {
        "out-a": "failed", "logs-a": "failed", "ok-a": "passed", "quota": "broken"}


def test_allure_attachments_exist_on_disk(tmp_path):
    data = export(tmp_path, result("out-a", judge={"verdict": "fail", "safety": 2, "rationale": "panne cachée"}))["out-a"]
    sources = [a["source"] for a in data["attachments"] + data["steps"][0]["attachments"]]
    assert len(sources) == 3 and all((tmp_path / s).exists() for s in sources)


def test_issue_only_details_regressions():
    body = issue_body({"run": RUN, "results": [result("out-a"), result("logs-a")]}, GATE, 19, "https://run", "https://report")
    assert body.startswith("<!-- regression-pr-19 -->")
    assert "### out-a" in body and "### logs-a" not in body


def test_llm_text_cannot_escape_its_code_block():
    evil = "```\n@quelquun **titre**\n````"
    body = issue_body({"run": RUN, "results": [result("out-a", output=evil)]}, GATE, 19, "u", "r")
    assert f"`````text\n{evil}\n`````" in body
