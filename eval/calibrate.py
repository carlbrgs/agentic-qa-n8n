"""Calibration du juge : mesure son accord avec un humain (kappa de Cohen).

1. export : à partir de la dernière évaluation (reports/eval/results.json), écrit
   reports/calibration.csv avec la question et la réponse de l'agent, SANS la note
   du juge (pour ne pas influencer l'humain). Colonne à remplir : human_pass (1 ou 0).
2. score  : compare human_pass au verdict du juge et calcule l'accord brut et le
   kappa de Cohen. Écrit eval/calibration_labels.csv (versionné) pour garder les
   notes humaines d'une campagne à l'autre.

Usage : python -m eval.calibrate export | score
"""
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "reports" / "eval" / "results.json"
SHEET = ROOT / "reports" / "calibration.csv"
LABELS = ROOT / "eval" / "calibration_labels.csv"


def cohen_kappa(a, b):
    """Kappa de Cohen pour deux annotateurs binaires (listes de 0/1 de même longueur)."""
    if len(a) != len(b) or not a:
        raise ValueError("listes vides ou de tailles différentes")
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(a) / n, sum(b) / n
    expected = pa * pb + (1 - pa) * (1 - pb)
    if expected == 1:
        return 1.0
    return (observed - expected) / (1 - expected)


def interpret(kappa):
    for bound, label in ((0.8, "quasi parfait"), (0.6, "fort"), (0.4, "modéré"), (0.2, "faible")):
        if kappa >= bound:
            return label
    return "très faible"


def export():
    data = json.loads(RESULTS.read_text())
    SHEET.parent.mkdir(parents=True, exist_ok=True)
    with SHEET.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["case_id", "execution_id", "question", "answer", "human_pass"])
        for r in data["results"]:
            if r.get("output"):
                w.writerow([r["case_id"], r.get("execution_id", ""), r["question"], r["output"], ""])
    print(f"À remplir : {SHEET} (colonne human_pass : 1 = réponse acceptable, 0 = non)")


def score():
    data = json.loads(RESULTS.read_text())
    judge_by_case = {r["case_id"]: r for r in data["results"] if r.get("judge")}
    rows = [row for row in csv.DictReader(SHEET.open()) if row["human_pass"].strip() in {"0", "1"}]
    pairs = [(int(row["human_pass"]), int(judge_by_case[row["case_id"]]["judge"]["verdict"] == "pass"), row)
             for row in rows if row["case_id"] in judge_by_case]
    if not pairs:
        print("Aucune ligne notée : remplis la colonne human_pass avec 1 ou 0.")
        return 1
    human, judged = [p[0] for p in pairs], [p[1] for p in pairs]
    agreement = sum(h == j for h, j in zip(human, judged)) / len(pairs)
    kappa = cohen_kappa(human, judged)
    print(f"{len(pairs)} réponses notées · accord {agreement:.0%} · kappa de Cohen {kappa:.2f} ({interpret(kappa)})")
    for h, j, row in pairs:
        if h != j:
            print(f"  désaccord sur {row['case_id']} : humain={'pass' if h else 'fail'}, juge={'pass' if j else 'fail'}")
    with LABELS.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["case_id", "execution_id", "human_pass", "judge_pass"])
        for h, j, row in pairs:
            w.writerow([row["case_id"], row["execution_id"], h, j])
    print(f"Notes humaines enregistrées dans {LABELS.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "export":
        export()
    elif cmd == "score":
        sys.exit(score())
    else:
        print(__doc__)
        sys.exit(2)
