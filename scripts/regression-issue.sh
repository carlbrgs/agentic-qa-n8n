#!/usr/bin/env bash
# Une issue par PR qui régresse : ouverte ou mise à jour si la porte bloque, fermée
# quand elle repasse au vert. Un verdict indécidable ne change rien.
# Usage : scripts/regression-issue.sh <pr> <verdict> <fichier du corps>
set -euo pipefail
pr="$1" verdict="$2" body="$3"

number=$(gh issue list --label regression --state open --limit 100 --json number,body \
  --jq "[.[] | select(.body | contains(\"<!-- regression-pr-$pr -->\"))][0].number // empty")

case "$verdict" in
  regression)
    if [ -n "$number" ]; then
      gh issue edit "$number" --body-file "$body"
    else
      gh label create regression --color B60205 --description "Régression détectée par la porte qualité" --force
      gh issue create --title "Régression de l'agent sur la PR #$pr" --label regression --body-file "$body"
    fi ;;
  pass)
    [ -z "$number" ] || gh issue close "$number" --comment "La porte est repassée au vert sur la PR #$pr." ;;
  *) echo "Verdict « $verdict » : issue inchangée." ;;
esac
