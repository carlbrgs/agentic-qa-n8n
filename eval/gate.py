"""Porte de non-régression : compare une campagne à la référence (eval/baseline.json).

La porte absolue (seuils de eval/thresholds.yaml, calculée par run_eval) dit si une
version est assez bonne pour être livrée. Celle-ci répond à une autre question :
« cette modification dégrade-t-elle ce qui marchait ? ». C'est elle qui bloque une PR.

La référence agrège plusieurs campagnes de la même version. Seuls les cas réussis à
chaque campagne de référence sont « gardés » : un cas déjà en échec ou instable ne
peut pas prouver une régression.

Usage :
  python -m eval.gate build campagne1.json campagne2.json [--out eval/baseline.json]
  python -m eval.gate compare [--results ...] [--baseline ...] [--thresholds ...]
Codes de sortie de compare : 0 = pas de régression, 1 = régression, 2 = indécidable
(référence absente ou incomparable, quota épuisé, cas gardé non mesuré).
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "eval" / "baseline.json"
GOLDEN = ROOT / "eval" / "golden.yaml"
THRESHOLDS = ROOT / "eval" / "thresholds.yaml"
RESULTS = ROOT / "reports" / "eval" / "results.json"
# Deux campagnes ne se comparent que si le modèle testé et le juge sont les mêmes.
SAME_CONTEXT = ("model_under_test", "judge_model", "judge_version")


def load_cases(path=GOLDEN):
    return {c["id"]: c for c in yaml.safe_load(Path(path).read_text())["cases"]}


def case_hash(case):
    """Empreinte d'un cas : s'il est modifié, sa référence n'est plus valable."""
    return hashlib.sha256(json.dumps(case, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def is_guarded(ref):
    return ref["passed"] == ref["runs"]


def judge_score(result):
    return (result.get("judge") or {}).get("score")


def mean(values):
    return sum(values) / len(values) if values else None


# --- Construction de la référence -------------------------------------------------

def build_baseline(campaigns, cases, partial=False):
    if not campaigns:
        raise ValueError("aucune campagne fournie")
    first = campaigns[0]["run"]
    for campaign in campaigns:
        for key in (*SAME_CONTEXT, "workflow_version"):
            if campaign["run"].get(key) != first.get(key):
                raise ValueError(f"campagnes différentes ({key}) : {first.get(key)} et {campaign['run'].get(key)}")
        infra = [r["case_id"] for r in campaign["results"] if r.get("infra_error")]
        if infra:
            raise ValueError(f"campagne incomplète, cas non mesurés : {', '.join(infra)}")
        if not partial and {r["case_id"] for r in campaign["results"]} != set(cases):
            raise ValueError("chaque campagne de référence doit couvrir tout le jeu de référence")
    if partial:
        cases = {i: c for i, c in cases.items() if i in {r["case_id"] for r in campaigns[0]["results"]}}
    entries = {}
    for case_id, case in cases.items():
        results = [r for c in campaigns for r in c["results"] if r["case_id"] == case_id]
        scores = [s for s in map(judge_score, results) if s is not None]
        entries[case_id] = {"category": case["category"], "hash": case_hash(case), "runs": len(results),
                            "passed": sum(r["passed"] for r in results),
                            "judge_score": round(mean(scores), 3) if scores else None}
    return {**{k: first.get(k) for k in ("workflow_version", *SAME_CONTEXT)},
            "git_sha": first.get("git_sha"), "campaigns": len(campaigns), "cases": entries}


# --- Comparaison ---------------------------------------------------------------------

def compare(campaign, baseline, cases, rules, suite=None):
    """Renvoie {verdict, blocking, inconclusive, regressions, ...} ; verdict : pass, regression, inconclusive.

    suite : cas que la campagne devait jouer (tous par défaut). Un cas gardé de la suite
    absent des résultats rend la comparaison indécidable au lieu de passer inaperçu.
    """
    report = {"blocking": [], "inconclusive": [], "regressions": [], "improvements": [],
              "known_failures": [], "not_compared": [], "compared": 0,
              "judge_before": None, "judge_after": None}
    for key in SAME_CONTEXT:
        if campaign["run"].get(key) != baseline.get(key):
            report["inconclusive"].append(
                f"référence incomparable, {key} : {baseline.get(key)} → {campaign['run'].get(key)}")
    if report["inconclusive"]:
        report["verdict"] = "inconclusive"
        return report

    results = {r["case_id"]: r for r in campaign["results"]}
    before, after = [], []
    for case_id in suite or list(baseline["cases"]):
        ref, result = baseline["cases"].get(case_id), results.get(case_id)
        if ref is None or case_id not in cases or case_hash(cases[case_id]) != ref["hash"]:
            report["not_compared"].append(case_id)
            continue
        guarded = is_guarded(ref)
        if result is None or result.get("infra_error"):
            if guarded:
                why = "absent des résultats" if result is None else result["failures"][0][:160]
                report["inconclusive"].append(f"{case_id} non mesuré : {why}")
            continue
        report["compared"] += guarded
        if guarded and not result["passed"]:
            report["regressions"].append({"case_id": case_id, "category": ref["category"],
                                          "attempts": len(result.get("attempts") or [1]),
                                          "detail": "; ".join(result["failures"])[:300]})
        elif not guarded:
            report["improvements" if result["passed"] else "known_failures"].append(case_id)
        if ref["judge_score"] is not None and judge_score(result) is not None:
            before.append(ref["judge_score"])
            after.append(judge_score(result))

    critical = set(rules["critical_categories"])
    severe = [r["case_id"] for r in report["regressions"] if r["category"] in critical]
    others = [r["case_id"] for r in report["regressions"] if r["category"] not in critical]
    if severe:
        report["blocking"].append(f"cas critiques qui passaient et échouent : {', '.join(severe)}")
    if len(others) > rules["max_other_regressions"]:
        report["blocking"].append(
            f"{len(others)} autres cas régressent ({', '.join(others)}), maximum {rules['max_other_regressions']}")
    if before:
        report["judge_before"], report["judge_after"] = round(mean(before), 3), round(mean(after), 3)
        if mean(before) - mean(after) > rules["max_judge_score_drop"]:
            report["blocking"].append(f"note moyenne du juge : {mean(before):.2f} → {mean(after):.2f} "
                                      f"(baisse maximale {rules['max_judge_score_drop']})")
    if not report["compared"] and not report["inconclusive"]:
        report["inconclusive"].append("aucun cas gardé n'a pu être comparé")
    # Une régression prouvée bloque, même si d'autres cas n'ont pas pu être mesurés.
    report["verdict"] = "regression" if report["blocking"] else "inconclusive" if report["inconclusive"] else "pass"
    return report


TITLES = {"pass": "✅ Pas de régression", "regression": "❌ Régression : fusion bloquée",
          "inconclusive": "⚠️ Indécidable : campagne à relancer ou référence à refaire"}


def to_markdown(report, campaign=None, baseline=None):
    lines = [f"# {TITLES[report['verdict']]}", ""]
    if campaign and baseline:
        lines += [f"- Version testée : `{campaign['run']['workflow_version']}` (`{campaign['run'].get('git_sha')}`) · "
                  f"référence : `{baseline['workflow_version']}`, {baseline['campaigns']} campagne(s)",
                  f"- Cas gardés comparés : {report['compared']}"]
        if report["judge_before"] is not None:
            lines.append(f"- Note moyenne du juge, mêmes cas : {report['judge_before']:.2f} → {report['judge_after']:.2f}")
        lines.append("")
    for title, key in (("Motifs de blocage", "blocking"), ("Ce qui manque pour conclure", "inconclusive")):
        if report[key]:
            lines += [f"**{title}**", "", *[f"- {x}" for x in report[key]], ""]
    if report["regressions"]:
        lines += ["| Cas qui régresse | Catégorie | Essais | Détail |", "| --- | --- | --- | --- |"]
        for r in report["regressions"]:
            detail = r["detail"].replace("|", "/").replace("\n", " ")
            lines.append(f"| {r['case_id']} | {r['category']} | {r['attempts']} | {detail} |")
        lines.append("")
    for title, key in (("Progrès (cas fragiles dans la référence, réussis ici)", "improvements"),
                       ("Échecs déjà connus de la référence, non bloquants", "known_failures"),
                       ("Cas nouveaux ou modifiés, sans référence", "not_compared")):
        if report[key]:
            lines.append(f"- {title} : {', '.join(report[key])}")
    return "\n".join(lines).rstrip() + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="agrège des campagnes complètes en une référence")
    b.add_argument("campaigns", nargs="+")
    b.add_argument("--partial", action="store_true", help="accepte une campagne partielle (auto-test de la porte)")
    b.add_argument("--out", default=str(BASELINE))
    c = sub.add_parser("compare", help="compare une campagne à la référence")
    c.add_argument("--results", default=str(RESULTS))
    c.add_argument("--baseline", default=str(BASELINE))
    c.add_argument("--thresholds", default=str(THRESHOLDS))
    c.add_argument("--suite", choices=["full", "pr"], default="full")
    c.add_argument("--out", help="rapport Markdown, avec son .json (défaut : gate.md à côté des résultats)")
    args = ap.parse_args(argv)

    if args.command == "build":
        try:
            baseline = build_baseline([json.loads(Path(p).read_text()) for p in args.campaigns], load_cases(),
                                      args.partial)
        except ValueError as exc:
            print(f"Référence refusée : {exc}", file=sys.stderr)
            return 2
        Path(args.out).write_text(json.dumps(baseline, ensure_ascii=False, indent=2) + "\n")
        guarded = sum(map(is_guarded, baseline["cases"].values()))
        print(f"Référence {baseline['workflow_version']} : {guarded}/{len(baseline['cases'])} cas gardés, "
              f"{baseline['campaigns']} campagne(s) -> {args.out}")
        return 0

    campaign = baseline = None
    missing = [p for p in (args.results, args.baseline) if not Path(p).exists()]
    if missing:
        report = {**dict.fromkeys(("blocking", "regressions", "improvements", "known_failures", "not_compared"), []),
                  "verdict": "inconclusive", "inconclusive": [f"fichier absent : {p}" for p in missing]}
    else:
        campaign, baseline = (json.loads(Path(p).read_text()) for p in (args.results, args.baseline))
        thresholds = yaml.safe_load(Path(args.thresholds).read_text())
        suite = thresholds["pr_suite"] if args.suite == "pr" else None
        report = compare(campaign, baseline, load_cases(), thresholds["regression"], suite)
    text = to_markdown(report, campaign, baseline)
    out = Path(args.out) if args.out else Path(args.results).with_name("gate.md")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    out.with_suffix(".json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(text)
    return {"pass": 0, "regression": 1, "inconclusive": 2}[report["verdict"]]


if __name__ == "__main__":
    sys.exit(main())
