#!/usr/bin/env bash
# Ajoute le contenu d'un dossier à la branche gh-pages (servie par GitHub Pages).
# La branche garde un seul commit : les rapports sont volumineux et régénérables.
# Usage : scripts/publish-pages.sh <dossier>
set -euo pipefail
source_dir=$(realpath "$1")
pages=$(mktemp -d)

if git fetch -q --depth 1 origin gh-pages 2>/dev/null; then
  git worktree add -q --detach "$pages" FETCH_HEAD
else
  git worktree add -q --detach "$pages" HEAD
  git -C "$pages" rm -rqf .
fi
cd "$pages"
git checkout -q --orphan "pages-$$"
for report in "$source_dir"/*/; do   # remplace le rapport d'une même PR
  rm -rf "./$(basename "$report")"
done
cp -r "$source_dir"/. .
touch .nojekyll   # sans lui, GitHub Pages ignore les fichiers commençant par « _ »
{
  echo '<!doctype html><html lang="fr"><meta charset="utf-8"><title>Rapports de qualité</title>'
  echo '<h1>Rapports de qualité par pull request</h1><ul>'
  for dir in $(ls -d pr-*/ | sort -t- -k2 -rn); do echo "<li><a href=\"$dir\">${dir%/}</a></li>"; done
  echo '</ul></html>'
} > index.html
git add -A
git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
  commit -q -m "Rapports de qualité"
git push -q --force origin HEAD:gh-pages
