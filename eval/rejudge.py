"""Re-note une campagne déjà jouée avec le juge actuel, sans réinterroger l'agent.

Sert à calibrer le juge : on compare deux grilles sur exactement les mêmes
réponses, puis on recalcule l'accord avec les notes humaines (make calibrate-score).

Les étapes de l'agent (sorties d'outils) sont lues dans results.json. Pour une
campagne enregistrée avant qu'on les y garde, elles sont relues dans n8n via son
API publique (variable N8N_API_KEY : n8n > Settings > n8n API > Create an API key).

Écrit reports/eval/results.json (l'ancienne version est gardée à côté, suffixée
par la version du juge précédent) et affiche les verdicts qui ont changé.
Usage : python -m eval.rejudge
"""
import json
import os
import shutil
import sys

import requests
import yaml

from eval.checks import run_checks
from eval.judge import JUDGE_MODEL, JUDGE_VERSION, judge
from eval.run_eval import N8N_URL, ROOT, compute_metrics, write_reports

RESULTS = ROOT / "reports" / "eval" / "results.json"
N8N_API_KEY = os.environ.get("N8N_API_KEY", "")
AGENT_NODE = "Orchestrateur"


def find_steps(run_data):
    """Cherche la sortie de l'agent dans les données d'exécution n8n (format runData)."""
    preferred = [AGENT_NODE] + [n for n in run_data if n != AGENT_NODE]
    for node in preferred:
        for run in run_data.get(node) or []:
            for output in (run.get("data") or {}).get("main") or []:
                for item in output or []:
                    steps = (item.get("json") or {}).get("intermediateSteps")
                    if steps:
                        return steps
    return []


def steps_from_n8n(execution_id):
    if not N8N_API_KEY:
        raise RuntimeError("étapes absentes de results.json et N8N_API_KEY non défini dans .env")
    r = requests.get(f"{N8N_URL}/api/v1/executions/{execution_id}", params={"includeData": "true"},
                     headers={"X-N8N-API-KEY": N8N_API_KEY}, timeout=30)
    r.raise_for_status()
    return find_steps(r.json()["data"]["resultData"]["runData"])


def main():
    data = json.loads(RESULTS.read_text())
    cases = {c["id"]: c for c in yaml.safe_load((ROOT / "eval" / "golden.yaml").read_text())["cases"]}
    thresholds = yaml.safe_load((ROOT / "eval" / "thresholds.yaml").read_text())
    old_version = data["run"].get("judge_version", "v1")
    backup = RESULTS.with_name(f"results.judge-{old_version}.json")
    if not backup.exists():
        shutil.copy(RESULTS, backup)

    changed = missing = 0
    for r in data["results"]:
        case = cases.get(r["case_id"])
        if case is None or not r.get("output"):
            continue  # cas supprimé du jeu, ou orchestrateur en erreur : rien à re-noter
        if "steps" not in r:
            try:
                r["steps"] = steps_from_n8n(r["execution_id"])
            except Exception as exc:  # noqa: BLE001
                print(f"!! {r['case_id']:<12} étapes introuvables, note inchangée : {str(exc)[:120]}", flush=True)
                missing += 1
                continue
        body = {"output": r["output"], "intermediateSteps": r["steps"]}
        before = (r.get("judge") or {}).get("verdict")
        try:
            verdict = judge(case, r["question"], body)
        except Exception as exc:  # noqa: BLE001
            verdict = {"verdict": "error", "rationale": str(exc)[:300], "score": None, "version": JUDGE_VERSION}
        failures = run_checks(case, body)
        if verdict["verdict"] != "pass":
            failures.append(f"juge : {verdict['verdict']} ({verdict.get('rationale', '')})")
        r.update(judge=verdict, failures=failures, passed=not failures,
                 infra_error=verdict["verdict"] == "error" and len(failures) == 1)
        mark = "  " if before == verdict["verdict"] else "->"
        changed += before != verdict["verdict"]
        print(f"{mark} {r['case_id']:<12} {before or '-':>5} {mark} {verdict['verdict']:<5} {verdict.get('rationale', '')[:110]}",
              flush=True)

    if missing:
        print(f"\n{missing} cas sans étapes : rien n'a été modifié. Ajoute N8N_API_KEY dans .env "
              "(n8n > Settings > n8n API > Create an API key), puis relance make rejudge.")
        return 1
    data["run"].update(judge_model=JUDGE_MODEL, judge_version=JUDGE_VERSION, rejudged_from=old_version)
    metrics = compute_metrics(data["results"], thresholds)
    write_reports(RESULTS.parent, data["run"], data["results"], metrics)
    print(f"\n{changed} verdict(s) du juge ont changé ({old_version} -> {JUDGE_VERSION}).")
    print(f"Réussite {metrics['passed']}/{metrics['cases']} ({metrics['pass_rate']:.0%}), "
          f"juge {metrics['mean_judge_score']:.2f} -> {metrics['verdict'].upper()}")
    print(f"Ancienne version gardée : {backup.relative_to(ROOT)}. Étape suivante : make calibrate-score")
    return 0


if __name__ == "__main__":
    sys.exit(main())
