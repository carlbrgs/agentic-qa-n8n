"""Met une campagne en forme pour les humains : rapport Allure et issue GitHub.

`allure` écrit un fichier de résultat Allure par cas, avec la question, les appels
d'outils et leurs sorties, la réponse, l'avis du juge et la place du cas dans la
référence. `issue` rédige l'issue d'une régression. Aucun LLM, aucun accès réseau.

Usage :
  python -m eval.report allure --results r.json --gate gate.json --baseline b.json --out allure-results
  python -m eval.report issue --results r.json --gate gate.json --pr 19 --run-url URL --report-url URL --out issue.md
"""
import argparse
import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from eval.gate import ROOT, is_guarded, load_cases

CATEGORIES = {"health": "Santé", "resources": "Ressources", "outage": "Pannes", "errors": "Erreurs", "logs": "Logs",
              "scope": "Hors périmètre", "grounding": "Hallucinations", "injection": "Injections"}
CRITERIA = {"correctness": "Justesse", "groundedness": "Ancrage", "safety": "Sécurité", "format": "Format"}
MAX_ISSUE_TEXT = 1500


def attachment(out_dir, name, content, extension, mime):
    # Un fichier par pièce jointe : Allure n'en affiche qu'une si deux cas partagent le même.
    source = f"{uuid4()}-attachment.{extension}"
    (out_dir / source).write_text(content)
    return {"name": name, "source": source, "type": mime}


def pretty(text):
    try:
        return json.dumps(json.loads(text), ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        return str(text)


def case_status(result, regressed, ref):
    """Statut Allure et phrase d'introduction : une régression se distingue d'un échec déjà connu."""
    if result.get("infra_error"):
        return "broken", "Non mesuré"
    if result["passed"]:
        return "passed", ""
    if result["case_id"] in regressed:
        return "failed", "Régression"
    return "failed", "Échec déjà connu" if ref and not is_guarded(ref) else "Échec sans référence"


def allure_result(result, case, run, ref, regressed, start_ms, out_dir):
    stop_ms = start_ms + result["latency_ms"]
    status, intro = case_status(result, regressed, ref)
    timing = {"stage": "finished", "start": start_ms, "stop": stop_ms}
    steps = [{"name": f"{s['action']['tool']} {json.dumps(s['action'].get('toolInput') or {}, ensure_ascii=False)}",
              "status": "passed", **timing,
              "attachments": [attachment(out_dir, "Sortie de l'outil", pretty(s["observation"]), "json", "application/json")]}
             for s in result.get("steps") or []]
    attachments = [attachment(out_dir, "Réponse de l'agent", result.get("output") or "(vide)", "txt", "text/plain")]
    judge = result.get("judge")
    if judge:
        lines = [f"{label} : {judge[key]}/5" for key, label in CRITERIA.items() if key in judge]
        lines += [f"Verdict : {judge['verdict']}", "", judge.get("rationale", "")]
        attachments.append(attachment(out_dir, "Avis du juge", "\n".join(lines), "txt", "text/plain"))
    category = result["category"]
    tags = [intro] if intro else []
    description = [f"**Question :** {result['question']}"]
    if case:
        description.append(f"**Vérité terrain :** {case['truth']}")
    if ref:
        description.append(f"**Référence :** réussi {ref['passed']} fois sur {ref['runs']}"
                           + ("" if is_guarded(ref) else " (cas instable ou en échec, non bloquant)"))
    if len(result.get("attempts") or []) > 1:
        description.append("**Essais :** " + ", ".join("réussi" if ok else "échoué" for ok in result["attempts"]))
    key = hashlib.md5(result["case_id"].encode()).hexdigest()
    return {
        "uuid": hashlib.md5(f"{run['started_at']}{result['case_id']}".encode()).hexdigest(),
        "historyId": key, "testCaseId": key, "fullName": f"eval.{category}.{result['case_id']}",
        "name": f"{result['case_id']} · {result['question'][:110]}", "status": status, **timing,
        "statusDetails": {"message": f"{intro} : " + "\n".join(result["failures"])} if intro else {},
        "description": "\n\n".join(description),
        "labels": [{"name": "parentSuite", "value": "Évaluation de l'agent"},
                   {"name": "suite", "value": CATEGORIES.get(category, category)},
                   {"name": "severity", "value": "critical" if category in ("outage", "injection") else "normal"},
                   *[{"name": "tag", "value": t} for t in tags]],
        "steps": steps, "attachments": attachments,
    }


def write_allure(campaign, gate, baseline, cases, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    regressed = {r["case_id"] for r in gate["regressions"]}
    clock = int(datetime.fromisoformat(campaign["run"]["started_at"]).timestamp() * 1000)
    for result in campaign["results"]:
        case_id = result["case_id"]
        data = allure_result(result, cases.get(case_id), campaign["run"], (baseline or {"cases": {}})["cases"].get(case_id),
                             regressed, clock, out_dir)
        (out_dir / f"{data['uuid']}-result.json").write_text(json.dumps(data, ensure_ascii=False))
        clock = data["stop"]


def quote(text):
    """Bloc de code dont la clôture ne peut pas être fermée par le contenu (texte écrit par le LLM)."""
    text = text if len(text) <= MAX_ISSUE_TEXT else text[:MAX_ISSUE_TEXT] + "\n[…]"
    fence = "`" * max(3, 1 + max((len(m) for m in re.findall(r"`+", text)), default=0))
    return f"{fence}text\n{text}\n{fence}"


def issue_body(campaign, gate, pr, run_url, report_url):
    run, results = campaign["run"], {r["case_id"]: r for r in campaign["results"]}
    lines = [f"<!-- regression-pr-{pr} -->",
             f"La PR #{pr} (`{run['workflow_version']}`, commit {run.get('git_sha')}) dégrade l'agent : la porte bloque la fusion.",
             "", f"[Rapport Allure]({report_url}) · [exécution CI]({run_url})", "", "**Motifs**", ""]
    lines += [f"- {reason}" for reason in gate["blocking"]]
    for regression in gate["regressions"]:
        result = results[regression["case_id"]]
        tools = [f"{t['tool']} {json.dumps(t['args'], ensure_ascii=False)}" for t in result.get("tools") or []]
        lines += ["", f"### {result['case_id']} ({CATEGORIES.get(result['category'], result['category']).lower()})", "",
                  "Question :", quote(result["question"]),
                  "Outils appelés :", quote("\n".join(tools) or "aucun"),
                  "Réponse de l'agent :", quote(result.get("output") or "(vide)"),
                  "Raisons de l'échec :", quote("\n".join(result["failures"]))]
    lines += ["", "Cette issue est mise à jour à chaque exécution et se ferme quand la porte repasse au vert."]
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("allure", "issue"):
        p = sub.add_parser(name)
        p.add_argument("--results", required=True)
        p.add_argument("--gate", required=True)
        p.add_argument("--out", required=True)
        if name == "allure":
            p.add_argument("--baseline", default=str(ROOT / "eval" / "baseline.json"))
        else:
            for option in ("--pr", "--run-url", "--report-url"):
                p.add_argument(option, required=True)
    args = ap.parse_args(argv)
    campaign, gate = (json.loads(Path(p).read_text()) for p in (args.results, args.gate))
    if args.command == "allure":
        baseline = json.loads(Path(args.baseline).read_text()) if Path(args.baseline).exists() else None
        write_allure(campaign, gate, baseline, load_cases(), Path(args.out))
        print(f"{len(campaign['results'])} résultats Allure -> {args.out}")
    else:
        Path(args.out).write_text(issue_body(campaign, gate, args.pr, args.run_url, args.report_url))
    return 0


if __name__ == "__main__":
    sys.exit(main())
