"""Le tableau de bord Grafana versionné correspond à son générateur, donc aux cas et aux seuils actuels."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_dashboard_is_up_to_date():
    done = subprocess.run([sys.executable, "sut/grafana/build.py", "--check"], cwd=ROOT, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
