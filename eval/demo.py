"""Démo en direct : simule une panne de demo-app, pose une question à l'agent, remet en état.

N'appelle ni le juge ni la porte. La question par défaut est celle du cas outage-05.
Usage : make demo [QUESTION="Pourquoi demo-app ne répond plus ?"]
"""
import argparse
import sys

import requests

from eval.checks import tool_calls
from eval.run_eval import ask, setup, teardown

QUESTION = "Tout va bien sur le VPS ?"


def render(status, body, latency_ms):
    """Texte affiché : outils appelés, réponse, durée."""
    if status != 200 or not body.get("output"):
        return f"L'agent n'a pas répondu (HTTP {status}) : {str(body.get('error', body))[:300]}"
    calls = [f"  {i}. {tool} " + " ".join(f"{k}={v}" for k, v in args.items())
             for i, (tool, args) in enumerate(tool_calls(body), 1)]
    return "\n".join(["Outils appelés :", *(calls or ["  aucun"]), "", body["output"].strip(), "",
                      f"({latency_ms / 1000:.1f} s)"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("question", nargs="?", default="")
    question = ap.parse_args(argv).question.strip() or QUESTION
    case = {"question": question, "setup": {"down": True}}
    try:
        print("Panne simulée de demo-app, attente de sa détection par Prometheus…", flush=True)
        setup(case)
        print(f"\nQuestion : {question}\n", flush=True)
        status, body, latency_ms = ask(case)
        print(render(status, body, latency_ms), flush=True)
        return 0 if status == 200 and body.get("output") else 1
    except (requests.RequestException, RuntimeError) as exc:
        print(f"Démo interrompue : {exc}", file=sys.stderr)
        return 2
    finally:
        try:
            teardown(case)
            print("\ndemo-app est remis en état.")
        except requests.RequestException as exc:
            print(f"\nATTENTION, demo-app est peut-être encore en panne simulée : {exc}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
