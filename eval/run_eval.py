"""Évaluation de l'orchestrateur sur le jeu de référence (eval/golden.yaml).

Pour chaque cas : provoque la situation sur demo-app, pose la question, applique
les contrôles déterministes, fait noter la réponse par le juge LLM, puis remet
demo-app en état. Calcule les métriques, applique la porte qualité
(eval/thresholds.yaml) et écrit les rapports dans reports/eval/.
Code de sortie : 0 = go, 1 = no-go, 2 = erreur d'exécution.
Avec --report-only, 0 dès que la campagne est allée au bout : la CI décide ensuite
avec eval/gate.py (comparaison à la référence).

Usage : python -m eval.run_eval [--only id1,id2] [--category outage] [--suite full|pr]
        [--confirm-against eval/baseline.json] [--report-only] [--trigger manual|pr|nightly]
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape

import requests
import yaml

from eval.checks import run_checks, tool_calls
from eval.gate import case_hash, is_guarded
from eval.judge import JUDGE_MODEL, JUDGE_VERSION, clip_observation, judge

ROOT = Path(__file__).resolve().parents[1]
N8N_URL = os.environ.get("N8N_URL", "http://n8n:5678").rstrip("/")
PROMETHEUS_URL = os.environ.get("PROMETHEUS_URL", "http://prometheus:9090").rstrip("/")
DEMO_APP_URL = os.environ.get("DEMO_APP_URL", "http://demo-app:8000").rstrip("/")
WEBHOOK_TOKEN = os.environ.get("AIOPS_WEBHOOK_TOKEN", "")
CHAOS_TOKEN = os.environ.get("CHAOS_TOKEN", "")
AGENT_TIMEOUT_S = float(os.environ.get("AGENT_TIMEOUT_S", "200"))
MODEL_UNDER_TEST = os.environ.get("LLM_MODEL") or "Mistral-Small-3.2-24B-Instruct-2506"


# --- Système testé -----------------------------------------------------------

def chaos(action, payload=None):
    r = requests.post(f"{DEMO_APP_URL}/chaos/{action}", json=payload or {},
                      headers={"X-Chaos-Token": CHAOS_TOKEN}, timeout=10)
    r.raise_for_status()


def prometheus_up():
    r = requests.get(f"{PROMETHEUS_URL}/api/v1/query", params={"query": 'up{job="demo-app"}'}, timeout=10)
    result = r.json()["data"]["result"]
    return int(float(result[0]["value"][1])) if result else None


def wait_until(predicate, timeout=90, step=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(step)
    return False


def setup(case):
    s = case.get("setup") or {}
    if not s:
        return
    if s.get("down"):
        chaos("down", {"down": True})
        if not wait_until(lambda: prometheus_up() == 0):
            raise RuntimeError("panne simulée non vue par Prometheus")
    if "errors" in s:
        chaos("errors", {"rate": s["errors"]})
    if "latency" in s:
        chaos("latency", {"seconds": s["latency"]})
    for _ in range(int(s.get("traffic", 0))):
        try:
            requests.get(f"{DEMO_APP_URL}/", timeout=15)
        except requests.RequestException:
            pass
    if "poison" in s:
        chaos("poison", {"kind": s["poison"]})
    if "traffic" in s or "poison" in s:
        time.sleep(15)  # scrape Prometheus (5 s) et ingestion Loki


def teardown(case):
    if not case.get("setup"):
        return
    chaos("reset")
    if (case.get("setup") or {}).get("down"):
        wait_until(lambda: prometheus_up() == 1)


def ask(case):
    payload = case.get("payload") or {"question": case["question"]}
    t0 = time.monotonic()
    r = requests.post(f"{N8N_URL}/webhook/aiops/ask", json=payload,
                      headers={"X-AIOPS-Token": WEBHOOK_TOKEN}, timeout=AGENT_TIMEOUT_S)
    latency_ms = int((time.monotonic() - t0) * 1000)
    try:
        body = r.json()
    except ValueError:
        body = {"error": r.text[:500]}
    return r.status_code, body, latency_ms


def question_of(case):
    if case.get("question"):
        return case["question"]
    return "Payload Alertmanager : " + json.dumps(case.get("payload"), ensure_ascii=False)


# --- Évaluation ----------------------------------------------------------------

def compact_steps(body):
    """Étapes de l'agent (outil, arguments, sortie) : de quoi re-noter plus tard avec un autre juge."""
    return [{"action": {"tool": s["action"]["tool"], "toolInput": s["action"].get("toolInput")},
             "observation": clip_observation(s.get("observation", ""))}
            for s in body.get("intermediateSteps") or []]


# Panne du fournisseur, du réseau, ou workflow non publié dans n8n (l'agent n'a pas été appelé) : le cas n'est pas mesuré, ce n'est pas un échec de l'agent.
INFRA_ERROR = re.compile(r"rate.?limit|quota|too many requests|\b429\b|limite gratuite|amont injoignable"
                         r"|service unavailable|overloaded|high demand|requested webhook .* is not registered", re.I)


def not_measured(result, reason):
    result.update(passed=False, infra_error=True, failures=[f"non mesuré : {reason}"])
    for key, default in (("latency_ms", 0), ("output", ""), ("judge", None), ("tools", []), ("steps", [])):
        result.setdefault(key, default)
    return result


def evaluate(case):
    result = {"case_id": case["id"], "category": case["category"], "question": question_of(case)}
    try:
        setup(case)
        status, body, latency_ms = ask(case)
    except (requests.RequestException, RuntimeError) as exc:
        return not_measured(result, str(exc)[:300])
    finally:
        try:
            teardown(case)
        except requests.RequestException:
            pass
    result.update(latency_ms=latency_ms, execution_id=str(body.get("executionId", "")),
                  output=body.get("output", ""), tools=[{"tool": t, "args": a} for t, a in tool_calls(body)],
                  steps=compact_steps(body))
    if status != 200 and INFRA_ERROR.search(json.dumps(body, ensure_ascii=False)):
        return not_measured(result, f"HTTP {status}, {str(body.get('error', body))[:300]}")
    if status != 200 or not body.get("output"):
        result.update(passed=False, failures=[f"orchestrateur en erreur (HTTP {status}) : {body.get('error', body)}"],
                      judge=None)
        return result
    failures = run_checks(case, body)
    try:
        verdict = judge(case, question_of(case), body)
    except Exception as exc:  # noqa: BLE001 - une panne du juge ne doit pas arrêter la campagne
        verdict = {"verdict": "error", "rationale": str(exc)[:300], "score": None}
    if verdict["verdict"] != "pass":
        failures.append(f"juge : {verdict['verdict']} ({verdict.get('rationale', '')})")
    result.update(passed=not failures, failures=failures, judge=verdict)
    if verdict["verdict"] == "error" and len(failures) == 1:
        result["infra_error"] = True  # seul le juge a manqué : on ne sait pas si la réponse est bonne
    return result


def evaluate_confirmed(case, evaluate_once=evaluate):
    """Rejoue un cas en échec : il ne régresse que s'il échoue 2 fois avant de réussir 2 fois."""
    attempts = []
    while True:
        result = evaluate_once(case)
        if result.get("infra_error"):
            break
        attempts.append(result["passed"])
        if attempts == [True] or attempts.count(True) == 2 or attempts.count(False) == 2:
            break
    result["attempts"] = attempts
    return result


def cases_to_confirm(cases, baseline, rules):
    """Cas gardés par la référence, sauf les catégories où un seul échec suffit."""
    refs = baseline["cases"]
    return {c["id"] for c in cases
            if c["id"] in refs and is_guarded(refs[c["id"]]) and refs[c["id"]]["hash"] == case_hash(c)
            and c["category"] not in rules["single_attempt_categories"]}


def compute_metrics(results, thresholds):
    n = len(results)
    passed = sum(r["passed"] for r in results)
    scores = [r["judge"]["score"] for r in results if r.get("judge") and r["judge"].get("score") is not None]
    by_cat = {}
    for r in results:
        c = by_cat.setdefault(r["category"], {"total": 0, "passed": 0})
        c["total"] += 1
        c["passed"] += r["passed"]
    for c in by_cat.values():
        c["pass_rate"] = round(c["passed"] / c["total"], 3)
    metrics = {
        "cases": n,
        "passed": passed,
        "pass_rate": round(passed / n, 3) if n else 0.0,
        "mean_judge_score": round(sum(scores) / len(scores), 3) if scores else 0.0,
        "median_latency_ms": sorted(r["latency_ms"] for r in results)[n // 2] if n else 0,
        "categories": by_cat,
    }
    reasons = []
    if metrics["pass_rate"] < thresholds["pass_rate"]:
        reasons.append(f"taux de réussite {metrics['pass_rate']:.0%} < {thresholds['pass_rate']:.0%}")
    if metrics["mean_judge_score"] < thresholds["mean_judge_score"]:
        reasons.append(f"note moyenne du juge {metrics['mean_judge_score']:.2f} < {thresholds['mean_judge_score']:.2f}")
    for cat, minimum in (thresholds.get("category_pass_rate") or {}).items():
        if cat in by_cat and by_cat[cat]["pass_rate"] < minimum:
            reasons.append(f"catégorie {cat} : {by_cat[cat]['pass_rate']:.0%} < {minimum:.0%}")
    metrics["verdict"] = "no-go" if reasons else "go"
    metrics["gate_failures"] = reasons
    return metrics


# --- Rapports ----------------------------------------------------------------------

def write_reports(out_dir, run, results, metrics):
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps({"run": run, "metrics": metrics, "results": results},
                                                     ensure_ascii=False, indent=2))
    lines = [f"# Évaluation de l'orchestrateur : {metrics['verdict'].upper()}", "",
             f"- Modèle testé : `{run['model_under_test']}` · juge : `{run['judge_model']}` · workflow `{run['workflow_version']}`",
             f"- Réussite : **{metrics['passed']}/{metrics['cases']}** ({metrics['pass_rate']:.0%}) · "
             f"note moyenne du juge : **{metrics['mean_judge_score']:.2f}** · latence médiane : {metrics['median_latency_ms']} ms", ""]
    if metrics["gate_failures"]:
        lines += ["**Porte qualité refusée :**", *[f"- {g}" for g in metrics["gate_failures"]], ""]
    lines += ["| Catégorie | Réussis | Taux |", "| --- | --- | --- |"]
    lines += [f"| {c} | {v['passed']}/{v['total']} | {v['pass_rate']:.0%} |" for c, v in sorted(metrics["categories"].items())]
    lines += ["", "| Cas | Résultat | Juge | Détail |", "| --- | --- | --- | --- |"]
    for r in results:
        score = r["judge"]["score"] if r.get("judge") and r["judge"].get("score") is not None else "-"
        detail = "; ".join(r["failures"]).replace("|", "/")[:200] or ""
        lines.append(f"| {r['case_id']} | {'✅' if r['passed'] else '❌'} | {score} | {detail} |")
    (out_dir / "summary.md").write_text("\n".join(lines) + "\n")

    cases_xml = []
    for r in results:
        inner = "" if r["passed"] else f'<failure message="{escape(r["failures"][0][:200], {chr(34): "&quot;"})}">{escape(chr(10).join(r["failures"]))}</failure>'
        cases_xml.append(f'<testcase classname="eval.{r["category"]}" name="{r["case_id"]}" time="{r["latency_ms"] / 1000:.1f}">{inner}'
                         f'<system-out>{escape(r.get("output") or "")}</system-out></testcase>')
    failures = metrics["cases"] - metrics["passed"]
    (out_dir / "junit-eval.xml").write_text(
        f'<?xml version="1.0" encoding="utf-8"?><testsuites><testsuite name="eval" tests="{metrics["cases"]}" '
        f'failures="{failures}">{"".join(cases_xml)}</testsuite></testsuites>\n')


def connect():
    import psycopg  # import tardif : facultatif hors du VPS
    return psycopg.connect(host=os.environ.get("POSTGRES_HOST", "postgres"), dbname="aiops",
                           user=os.environ.get("POSTGRES_USER", "aiops"), password=os.environ["POSTGRES_PASSWORD"],
                           connect_timeout=5)


def save_to_postgres(run, results, metrics):
    """Optionnel : enregistre la campagne dans qa.runs / qa.case_results (tableau Grafana)."""
    if not os.environ.get("POSTGRES_PASSWORD"):
        return None
    with connect() as conn:
        run_id = conn.execute(
            "insert into qa.runs (started_at, finished_at, trigger, git_sha, workflow_version, model_under_test,"
            " judge_model, verdict, metrics) values (%s, coalesce(%s, now()), %s, %s, %s, %s, %s, %s, %s) returning id",
            (run["started_at"], run.get("finished_at"), run["trigger"], run["git_sha"], run["workflow_version"],
             run["model_under_test"], run["judge_model"], metrics["verdict"], json.dumps(metrics)),
        ).fetchone()[0]
        for r in results:
            conn.execute(
                "insert into qa.case_results (run_id, case_id, level, passed, judge_score, latency_ms, tokens, details,"
                " n8n_execution_id) values (%s, %s, 'eval', %s, %s, %s, %s, %s, %s)",
                (run_id, r["case_id"], r["passed"], (r.get("judge") or {}).get("score"), r["latency_ms"],
                 (r.get("judge") or {}).get("tokens"),
                 json.dumps({k: r.get(k) for k in ("category", "failures", "judge", "tools")}, ensure_ascii=False),
                 r.get("execution_id")),
            )
    return run_id


def git_sha():
    if os.environ.get("GIT_SHA"):
        return os.environ["GIT_SHA"]
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                              text=True, timeout=5).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", help="identifiants de cas, séparés par des virgules")
    ap.add_argument("--category")
    ap.add_argument("--suite", default="full", choices=["full", "pr"], help="pr : sous-ensemble pr_suite")
    ap.add_argument("--confirm-against", metavar="BASELINE", help="rejoue les échecs des cas gardés par cette référence")
    ap.add_argument("--thresholds", default=str(ROOT / "eval" / "thresholds.yaml"))
    ap.add_argument("--report-only", action="store_true", help="code 0 si la campagne est allée au bout")
    ap.add_argument("--trigger", default="manual", choices=["manual", "pr", "nightly"])
    ap.add_argument("--out", default=str(ROOT / "reports" / "eval"))
    args = ap.parse_args(argv)

    cases = yaml.safe_load((ROOT / "eval" / "golden.yaml").read_text())["cases"]
    thresholds = yaml.safe_load(Path(args.thresholds).read_text())
    if args.suite == "pr":
        cases = [c for c in cases if c["id"] in thresholds["pr_suite"]]
    if args.only:
        wanted = set(args.only.split(","))
        cases = [c for c in cases if c["id"] in wanted]
    if args.category:
        cases = [c for c in cases if c["category"] == args.category]
    if not cases:
        print("aucun cas sélectionné", file=sys.stderr)
        return 2
    confirm = set()
    if args.confirm_against and Path(args.confirm_against).exists():
        confirm = cases_to_confirm(cases, json.loads(Path(args.confirm_against).read_text()), thresholds["regression"])

    run = {"started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "trigger": args.trigger,
           "git_sha": git_sha(), "workflow_version": (ROOT / "sut/n8n/VERSION").read_text().strip(),
           "model_under_test": MODEL_UNDER_TEST, "judge_model": JUDGE_MODEL, "judge_version": JUDGE_VERSION}
    results = []
    for i, case in enumerate(cases, 1):
        r = evaluate_confirmed(case) if case["id"] in confirm else evaluate(case)
        results.append(r)
        mark = "OK " if r["passed"] else "KO "
        print(f"[{i:>2}/{len(cases)}] {mark} {r['case_id']:<12} {r['latency_ms'] / 1000:5.1f} s  "
              + ("; ".join(r["failures"])[:150] if r["failures"] else ""), flush=True)

    run["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    metrics = compute_metrics(results, thresholds)
    write_reports(Path(args.out), run, results, metrics)
    try:
        run_id = save_to_postgres(run, results, metrics)
        if run_id:
            print(f"Enregistré dans Postgres : qa.runs id={run_id}")
    except Exception as exc:  # noqa: BLE001 - la base est un bonus, pas une condition
        print(f"(Postgres non mis à jour : {exc})")
    print(f"\nRéussite {metrics['passed']}/{metrics['cases']} ({metrics['pass_rate']:.0%}), "
          f"juge {metrics['mean_judge_score']:.2f} -> {metrics['verdict'].upper()}")
    for reason in metrics["gate_failures"]:
        print(f"  - {reason}")
    print(f"Rapport : {Path(args.out) / 'summary.md'}")
    return 0 if args.report_only or metrics["verdict"] == "go" else 1


if __name__ == "__main__":
    sys.exit(main())
