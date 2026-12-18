"""Calibration du juge : mesure son accord avec un humain (kappa de Cohen).

1. export : à partir de la dernière évaluation (reports/eval/results.json), écrit
   reports/calibration.csv avec la question et la réponse de l'agent, SANS la note
   du juge (pour ne pas influencer l'humain). Colonne à remplir : human_pass (1 ou 0).
2. score  : compare human_pass au verdict du juge et calcule l'accord brut et le
   kappa de Cohen. Écrit eval/calibration_labels.csv (versionné) pour garder les
   notes humaines d'une campagne à l'autre.

3. label  : alternative à l'édition du CSV, affiche chaque réponse dans le
   terminal et demande 1 (acceptable), 0 (non), s (passer) ou q (quitter).

   Avec des identifiants (label health-01,inj-03), re-note ces cas même déjà notés.

Usage : python -m eval.calibrate export | label [ids] | score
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


def read_sheet():
    """Lit la feuille en tolérant les lignes abîmées par une édition à la main.
    Renvoie (lignes notées, avertissements)."""
    rows, warnings = [], []
    with SHEET.open(newline="") as f:
        for row in csv.DictReader(f):
            case_id = (row.get("case_id") or "").strip() or "?"
            value = row.get("human_pass")
            extra = row.get(None)  # champs en trop : guillemet ou virgule en trop dans la réponse
            if value is None or extra:
                warnings.append(f"{case_id} : ligne mal formée (guillemet ou virgule déplacés), ignorée")
                continue
            value = value.strip()
            if value in {"0", "1"}:
                rows.append(row)
            elif value:
                warnings.append(f"{case_id} : human_pass = {value!r} (attendu 1 ou 0), ignorée")
    return rows, warnings


def label(only=None):
    """Note les réponses sans note ; avec only, re-note ces cas même s'ils ont déjà une note."""
    with SHEET.open(newline="") as f:
        reader = csv.DictReader(f)
        fields, rows = reader.fieldnames, list(reader)
    if only:
        todo = [r for r in rows if r["case_id"] in only]
        unknown = only - {r["case_id"] for r in todo}
        if unknown:
            print(f"Cas absents de la feuille : {', '.join(sorted(unknown))}")
    else:
        todo = [r for r in rows if (r.get("human_pass") or "").strip() not in {"0", "1"}]
    print(f"{len(todo)} réponse(s) à noter. 1 = acceptable, 0 = non, s = passer, q = quitter.\n")
    try:
        for i, row in enumerate(todo, 1):
            print("=" * 78)
            current = (row.get("human_pass") or "").strip()
            print(f"[{i}/{len(todo)}] {row['case_id']}  ·  Question : {row['question']}"
                  + (f"  ·  note actuelle : {current}" if current else "") + "\n")
            print(row["answer"])
            print()
            while True:
                choice = input("Ta note (1/0/s/q) : ").strip().lower()
                if choice in {"0", "1", "s", "q"}:
                    break
            if choice == "q":
                break
            if choice in {"0", "1"}:
                row["human_pass"] = choice
    finally:
        with SHEET.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            for row in rows:
                w.writerow({k: (row.get(k) or "") for k in fields})
        done = sum((r.get("human_pass") or "").strip() in {"0", "1"} for r in rows)
        print(f"\nEnregistré : {done} réponse(s) notée(s) dans {SHEET}")


def score():
    data = json.loads(RESULTS.read_text())
    judge_by_case = {r["case_id"]: r for r in data["results"] if r.get("judge")}
    rows, warnings = read_sheet()
    for warning in warnings:
        print(f"Attention : {warning}")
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
    elif cmd == "label":
        ids = {c.strip() for arg in sys.argv[2:] for c in arg.split(",") if c.strip()}
        label(ids or None)
    elif cmd == "score":
        sys.exit(score())
    else:
        print(__doc__)
        sys.exit(2)
