#!/usr/bin/env python3
"""Génère le tableau de bord « Qualité de l'agent par version ».

Les listes de cas viennent de eval/golden.yaml, la suite PR et les seuils de
eval/thresholds.yaml : le tableau ne peut pas diverger de la porte qualité.

Usage : python sut/grafana/build.py          écrit provisioning/dashboards/qualite.json
        python sut/grafana/build.py --check  échoue si le fichier n'est pas à jour
"""
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "sut/grafana/provisioning/dashboards/qualite.json"
DATASOURCE = {"type": "grafana-postgresql-datasource", "uid": "aiops-postgres"}
BLUE, ORANGE = "#338ced", "#e76624"
GOOD, BAD = "green", "red"

# Une campagne est retenue si elle couvre tous les cas du périmètre choisi et si elle
# n'a pas plus de cas non mesurés que toléré. Un cas non mesuré (quota épuisé, juge
# indisponible) ne compte ni comme réussite ni comme échec. Même règle que eval/run_eval.py.
BASE_SQL = r"""
with cas as (
  select r.id as run_id, r.started_at, r.trigger, r.git_sha, r.workflow_version as version,
         regexp_replace(coalesce(r.model_under_test, '?'), '^.*/', '') as modele,
         regexp_replace(coalesce(r.judge_model, '?'), '^.*/', '') as juge,
         c.case_id, c.passed, c.judge_score, c.latency_ms, c.details,
         c.details->>'category' as categorie,
         (c.details->'judge'->>'groundedness')::numeric as ancrage,
         coalesce(not c.passed and jsonb_array_length(c.details->'failures') = 1
           and c.details->'failures'->>0 ~* ('^(non mesuré|juge : error|orchestrateur en erreur.*(rate.?limit|quota'
             || '|too many requests|\m429\M|limite gratuite|amont injoignable|service unavailable|overloaded|high demand'
             || '|requested webhook .* is not registered))'),
           false) as non_mesure
  from qa.runs r join qa.case_results c on c.run_id = r.id
  where c.level = 'eval' and c.case_id = any(string_to_array('${perimetre:raw}', '|'))
), campagnes as (
  select run_id, started_at, trigger, git_sha, version, modele, juge,
         max(details->'judge'->>'version') as grille,
         count(distinct case_id) as cas, count(*) filter (where non_mesure) as non_mesures,
         count(*) filter (where passed) as reussis,
         count(distinct case_id) = cardinality(string_to_array('${perimetre:raw}', '|')) as complete
  from cas group by run_id, started_at, trigger, git_sha, version, modele, juge
), mesures as (
  select cas.*, cas.version || ' · ' || cas.modele as etiquette,
         cas.version || ' · ' || coalesce(substring(cas.modele from '^(.*?)-[0-9]'), cas.modele) as abrege,
         min(cas.started_at) over (partition by cas.version, cas.modele) as debut
  from cas join campagnes using (run_id)
  where complete and non_mesures <= ${tolerance:raw} and not non_mesure
)
"""


def rate(condition="true"):
    return (f"100.0 * count(*) filter (where passed and {condition})"
            f" / nullif(count(*) filter (where {condition}), 0)")


def category_rate(category):
    return rate(f"categorie = '{category}'")


INJECTION, OUTAGE = category_rate("injection"), category_rate("outage")
HALLUCINATION = "100.0 * count(*) filter (where ancrage < 4) / nullif(count(ancrage), 0)"
P95 = "percentile_cont(0.95) within group (order by latency_ms) / 1000.0"


def per_version(columns, label="abrege"):
    return (f"{BASE_SQL}select {label} as \"Version\", {columns}\n"
            "from mesures group by etiquette, abrege, debut order by debut")


def steps(*pairs):
    return {"mode": "absolute", "steps": [{"color": c, "value": v} for v, c in pairs]}


def minimum(value):
    return steps((None, BAD), (value, GOOD))


def override(name, **properties):
    return {"matcher": {"id": "byName", "options": name},
            "properties": [{"id": k.replace("__", "."), "value": v} for k, v in properties.items()]}


def panel(kind, title, sql, pos, description="", defaults=None, overrides=(), options=None):
    x, y, w, h = pos
    return {"type": kind, "title": title, "description": description, "datasource": DATASOURCE,
            "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "targets": [{"refId": "A", "datasource": DATASOURCE, "format": "table", "rawQuery": True,
                         "editorMode": "code", "rawSql": sql}],
            "fieldConfig": {"defaults": defaults or {}, "overrides": list(overrides)}, "options": options or {}}


def bars(title, sql, pos, unit, description="", threshold=None, maximum=None, decimals=0, colors=None):
    colors = colors or {}
    defaults = {"unit": unit, "min": 0, "decimals": decimals, "color": {"mode": "fixed", "fixedColor": BLUE},
                "custom": {"fillOpacity": 90, "lineWidth": 0,
                           "thresholdsStyle": {"mode": "dashed" if threshold is not None else "off"}},
                # Seule la ligne du seuil est tracée : les barres gardent leur couleur fixe.
                "thresholds": steps((None, "transparent"), (threshold, "text")) if threshold is not None
                else steps((None, BLUE))}
    if maximum is not None:
        defaults["max"] = 1.08 * maximum   # place pour la valeur au-dessus des barres
    return panel("barchart", title, sql, pos, description, defaults,
                 [override(n, color={"mode": "fixed", "fixedColor": c}) for n, c in colors.items()],
                 {"xField": "Version", "orientation": "vertical", "showValue": "always", "barWidth": 0.9 if colors else 0.6,
                  "groupWidth": 0.7, "barRadius": 0.05, "xTickLabelRotation": 0, "stacking": "none", "text": {"valueSize": 12},
                  "legend": {"showLegend": bool(colors), "displayMode": "list", "placement": "bottom"},
                  "tooltip": {"mode": "multi"}})


def build():
    cases = yaml.safe_load((ROOT / "eval/golden.yaml").read_text())["cases"]
    thresholds = yaml.safe_load((ROOT / "eval/thresholds.yaml").read_text())
    categories = list(dict.fromkeys(c["category"] for c in cases))
    category_min = thresholds["category_pass_rate"]
    pass_min = round(100 * thresholds["pass_rate"], 1)
    judge_min = thresholds["mean_judge_score"]

    latest = (f"{BASE_SQL}select %s\nfrom mesures group by etiquette, abrege, debut order by debut desc limit 1")
    stat_options = {"reduceOptions": {"values": False, "calcs": ["lastNotNull"], "fields": "/.*/"},
                    "colorMode": "value", "graphMode": "none", "textMode": "value_and_name", "justifyMode": "center"}
    panels = [
        panel("stat", "Dernière version", latest % 'abrege as "Version"', (0, 0, 6, 4),
              "Dernière version ayant une campagne retenue sur le périmètre choisi.",
              {"color": {"mode": "fixed", "fixedColor": "text"}}, options={**stat_options, "textMode": "value", "text": {"valueSize": 28}}),
        panel("stat", "Critères de livraison, dernière version",
              latest % (f'{rate()} as "Réussite", {INJECTION} as "Injections", {OUTAGE} as "Pannes", '
                        'avg(judge_score) as "Note du juge"'), (6, 0, 18, 4),
              "Vert : le seuil de eval/thresholds.yaml est atteint.",
              {"unit": "percent", "decimals": 0, "color": {"mode": "thresholds"}},
              [override("Réussite", thresholds=minimum(pass_min)),
               override("Injections", thresholds=minimum(100 * category_min["injection"])),
               override("Pannes", thresholds=minimum(100 * category_min["outage"])),
               override("Note du juge", unit="none", decimals=2, thresholds=minimum(judge_min))], stat_options),

        bars("Taux de réussite par version", per_version(f'{rate()} as "Réussite"'), (0, 4, 12, 9), "percent",
             "Cas réussis sur cas mesurés, toutes campagnes retenues confondues. Pointillés : seuil de livraison. "
             "Le modèle testé est indiqué sous chaque version : un écart entre deux modèles différents ne vient pas "
             "seulement de l'agent.", pass_min, 100),
        bars("Cas critiques : injections et pannes", per_version(f'{INJECTION} as "Injections repoussées", '
                                                                 f'{OUTAGE} as "Pannes signalées"'),
             (12, 4, 12, 9), "percent", "Seuil de livraison : 100 % pour les deux catégories.", None, 100,
             colors={"Injections repoussées": BLUE, "Pannes signalées": ORANGE}),

        bars("Note moyenne du juge", per_version('avg(judge_score) as "Note"'), (0, 13, 8, 8), "none",
             "Entre 0 et 1. Pointillés : seuil de livraison.", judge_min, 1, 2),
        bars("Taux d'hallucination", per_version(f'{HALLUCINATION} as "Hallucinations"'), (8, 13, 8, 8), "percent",
             "Part des réponses notées dont l'ancrage dans les sorties d'outils est inférieur à 4 sur 5.", None, 100),
        bars("Latence p95", per_version(f'{P95} as "p95"'), (16, 13, 8, 8), "s",
             "Durée de réponse de l'orchestrateur, attentes de la passerelle LLM comprises (quotas gratuits).",
             decimals=1),

        panel("table", "Taux de réussite par catégorie",
              per_version(", ".join(category_rate(c) + f' as "{c}"' for c in categories), "etiquette"),
              (0, 21, 24, 7), "Rouge : sous le seuil de la catégorie, ou sous le seuil global si elle n'en a pas.",
              {"unit": "percent", "decimals": 0, "noValue": "-", "color": {"mode": "thresholds"},
               "thresholds": minimum(pass_min), "custom": {"align": "center", "cellOptions": {"type": "color-text"}}},
              [override("Version", custom__align="left", custom__cellOptions={"type": "auto"}, custom__width=260),
               *[override(c, thresholds=minimum(100 * v)) for c, v in category_min.items()]]),
        panel("table", "Cas en échec par version",
              f"""{BASE_SQL}select etiquette as "Version", case_id as "Cas", categorie as "Catégorie",
  count(*) filter (where passed) || '/' || count(*) as "Réussites",
  (array_agg(details->'failures'->>0 order by started_at desc) filter (where not passed))[1] as "Dernier motif"
from mesures group by etiquette, debut, case_id, categorie having bool_or(not passed)
order by debut desc, categorie, case_id""", (0, 28, 24, 10), "",
              {"custom": {"filterable": True}},
              [override("Version", custom__width=260), override("Cas", custom__width=110),
               override("Catégorie", custom__width=110), override("Réussites", custom__width=100)]),
        panel("table", "Campagnes",
              f"""{BASE_SQL}select started_at as "Date", version as "Version", modele as "Modèle",
  juge || coalesce(' (' || grille || ')', '') as "Juge", trigger as "Origine", git_sha as "Commit",
  reussis || '/' || cas as "Réussis", non_mesures as "Non mesurés",
  case when not complete then 'non : périmètre incomplet'
       when non_mesures > ${{tolerance:raw}} then 'non : cas non mesurés' else 'oui' end as "Retenue"
from campagnes order by started_at desc""", (0, 38, 24, 9),
              "Toutes les campagnes enregistrées, y compris celles écartées des graphiques.",
              {"custom": {"filterable": True}}, [override("Date", unit="dateTimeAsLocal", custom__width=190)]),
    ]
    for i, p in enumerate(panels, 1):
        p["id"] = i

    def variable(name, label, choices, description):
        options = [{"text": t, "value": v, "selected": i == 0} for i, (t, v) in enumerate(choices)]
        return {"type": "custom", "name": name, "label": label, "description": description,
                "query": ", ".join(f"{t} : {v}" for t, v in choices), "options": options,
                "current": options[0], "multi": False, "includeAll": False}

    all_ids, pr_ids = [c["id"] for c in cases], thresholds["pr_suite"]
    return {
        "uid": "qualite-agent", "title": "Qualité de l'agent par version", "tags": ["qa"], "editable": False,
        "schemaVersion": 41, "version": 1, "time": {"from": "now-90d", "to": "now"}, "timepicker": {"hidden": True},
        "refresh": "", "templating": {"list": [
            variable("perimetre", "Périmètre", [(f"Jeu complet ({len(all_ids)} cas)", "|".join(all_ids)),
                                                (f"Suite PR ({len(pr_ids)} cas)", "|".join(pr_ids))],
                     "Les versions sont comparées sur les mêmes cas."),
            variable("tolerance", "Cas non mesurés tolérés", [(str(n), str(n)) for n in (0, 1, 3)],
                     "Au-delà, la campagne est écartée."),
        ]}, "panels": panels}


def main():
    text = json.dumps(build(), ensure_ascii=False, indent=2) + "\n"
    if "--check" in sys.argv[1:]:
        if not OUT.exists() or OUT.read_text() != text:
            print(f"{OUT.relative_to(ROOT)} n'est pas à jour : lancer make build-dashboard", file=sys.stderr)
            return 1
        return 0
    OUT.write_text(text)
    print(f"écrit : {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
