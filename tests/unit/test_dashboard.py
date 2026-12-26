"""Le tableau de bord Grafana versionné correspond à son générateur, donc aux cas et aux seuils actuels."""
import subprocess
import sys
from pathlib import Path

from eval.run_eval import INFRA_ERROR

ROOT = Path(__file__).resolve().parents[2]


def test_dashboard_is_up_to_date():
    done = subprocess.run([sys.executable, "sut/grafana/build.py", "--check"], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_same_unmeasured_rule_as_run_eval():
    """Un cas non mesuré par run_eval doit l'être aussi dans Grafana (campagnes déjà en base comprises)."""
    sql = (ROOT / "sut/grafana/build.py").read_text()
    for alternative in INFRA_ERROR.pattern.replace(r"\b429\b", r"\m429\M").split("|"):
        assert alternative in sql, alternative
