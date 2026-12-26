"""Enregistre dans Postgres une campagne jouée ailleurs (CI), pour la voir dans Grafana.

La CI tourne sur une machine jetable, sans accès à la base du VPS : on importe le
results.json de son artefact « rapports-evaluation » ou « campagnes-reference ».
Relançable : une campagne déjà enregistrée est ignorée.

Usage : make import-campaign FILES="reports/ci/eval/results.json"
"""
import json
import os
import sys
from pathlib import Path

from eval.run_eval import connect, save_to_postgres


def already_saved(run):
    with connect() as conn:
        return conn.execute("select id from qa.runs where started_at = %s and workflow_version = %s"
                            " and git_sha is not distinct from %s",
                            (run["started_at"], run["workflow_version"], run["git_sha"])).fetchone()


def main(paths):
    if not paths or not os.environ.get("POSTGRES_PASSWORD"):
        print("Usage : make import-campaign FILES=\"…/results.json\" (POSTGRES_PASSWORD requis dans .env)",
              file=sys.stderr)
        return 2
    for path in paths:
        data = json.loads(Path(path).read_text())
        run, metrics = data["run"], data["metrics"]
        label = f"{run['workflow_version']}, {metrics['passed']}/{metrics['cases']}, {run['started_at']}"
        existing = already_saved(run)
        if existing:
            print(f"Déjà enregistrée (qa.runs id={existing[0]}) : {label}")
        else:
            print(f"Importée (qa.runs id={save_to_postgres(run, data['results'], metrics)}) : {label}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
