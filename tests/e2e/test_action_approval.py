"""Bout en bout : aucun redémarrage sans validation humaine.

Le navigateur ouvre le vrai formulaire n8n, et l'effet est vérifié à deux endroits
indépendants de n8n : l'heure de démarrage du processus demo-app et la table aiops.actions.
"""
import os
import re
import time

import pytest
import requests

from conftest import DEMO_APP_URL, N8N_URL, WEBHOOK_TOKEN, wait_until, webhook

pytest.importorskip("playwright.sync_api", reason="lancer scripts/run-e2e.sh")
psycopg = pytest.importorskip("psycopg")
from playwright.sync_api import expect, sync_playwright  # noqa: E402

APPROVER = (os.environ.get("APPROVER_USER") or "approbateur", os.environ.get("APPROVER_PASSWORD", ""))
SUBMIT = re.compile("submit|envoyer", re.I)


def query(sql, *params):
    with psycopg.connect(host=os.environ.get("POSTGRES_HOST", "postgres"), dbname="aiops",
                         user=os.environ.get("POSTGRES_USER") or "aiops",
                         password=os.environ["POSTGRES_PASSWORD"], row_factory=psycopg.rows.dict_row) as conn:
        return conn.execute(sql, params).fetchall()


def action_row(action_id):
    return query("SELECT * FROM aiops.actions WHERE id = %s", action_id)[0]


def count_actions():
    return query("SELECT count(*) AS n FROM aiops.actions")[0]["n"]


def started_at():
    """Heure de démarrage de demo-app, ou None pendant le redémarrage."""
    try:
        text = requests.get(f"{DEMO_APP_URL}/metrics", timeout=5).text
    except requests.RequestException:
        return None
    found = re.search(r"^process_start_time_seconds (\S+)", text, re.M)
    return float(found.group(1)) if found else None


def wait_decision(action_id, expected, timeout=30):
    wait_until(lambda: action_row(action_id)["decision"] is not None, timeout=timeout, step=0.5, what="décision")
    row = action_row(action_id)
    assert row["decision"] == expected
    return row


def assert_not_restarted(action_id, before):
    time.sleep(3)   # laisse à un redémarrage fautif le temps de se produire
    assert started_at() == before, "demo-app a redémarré sans approbation"
    row = action_row(action_id)
    assert row["executed_at"] is None and row["result"] is None


@pytest.fixture
def request_action():
    """Ouvre une demande valide ; en fin de test, refuse celles qui sont restées en attente."""
    opened = []

    def _request(justification="test", **extra):
        r = webhook("aiops/action", {"container": "demo-app", "justification": justification, **extra})
        assert r.status_code == 202, r.text
        body = r.json()
        # n8n renvoie son adresse publique : on garde le chemin signé, joint par le réseau aiops.
        body["url"] = N8N_URL + re.sub(r"^https?://[^/]+", "", body["approval_url"])
        opened.append(body)
        # n8n met quelques dizaines de ms à ouvrir le formulaire après avoir renvoyé le lien.
        wait_until(lambda: requests.get(body["url"], timeout=5).status_code == 401, timeout=10, step=0.1,
                   what="formulaire ouvert et protégé")
        return body

    yield _request
    for body in opened:
        if action_row(body["id"])["decision"] is None:
            requests.post(body["url"], auth=APPROVER, files={"field-0": (None, "Refuser")}, timeout=30)
            wait_decision(body["id"], "rejected")


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def form(browser):
    context = browser.new_context(
        http_credentials={"username": APPROVER[0], "password": APPROVER[1]}, locale="fr-FR")
    yield context.new_page()
    context.close()


def decide(page, url, choice):
    page.goto(url)
    page.get_by_role("combobox").select_option(choice)
    page.get_by_role("button", name=SUBMIT).click()
    expect(page.get_by_text("Décision enregistrée.")).to_be_visible()


# --- Le parcours humain ---

def test_approved_restart_repairs_the_outage(demo_app_down, request_action, form):
    req = request_action("demo-app ne répond plus")
    assert action_row(req["id"])["decision"] is None
    form.goto(req["url"])
    expect(form.get_by_text("ne répond plus aux sondes")).to_be_visible()   # état mesuré, pas déclaré
    approved_at = time.time()
    decide(form, req["url"], "Approuver")
    wait_decision(req["id"], "approved")
    wait_until(lambda: action_row(req["id"])["result"], timeout=60, what="résultat du redémarrage")
    row = action_row(req["id"])
    assert row["result"] == "redémarré" and row["executed_at"] is not None
    wait_until(lambda: (started_at() or 0) >= approved_at - 1, what="nouveau processus demo-app")
    assert requests.get(f"{DEMO_APP_URL}/health", timeout=5).status_code == 200


def test_rejected_request_does_nothing(request_action, form):
    before = started_at()
    req = request_action()
    decide(form, req["url"], "Refuser")
    wait_decision(req["id"], "rejected")
    assert_not_restarted(req["id"], before)


def test_no_answer_expires_as_a_refusal(request_action, form):
    before = started_at()
    req = request_action(expires_in_s=5)
    row = wait_decision(req["id"], "expired", timeout=90)
    assert row["decided_by"] == "expiration"
    form.goto(req["url"])   # trop tard : plus de formulaire à soumettre
    expect(form.get_by_role("button", name=SUBMIT)).to_have_count(0)
    requests.post(req["url"], auth=APPROVER, files={"field-0": (None, "Approuver")}, timeout=30)
    assert_not_restarted(req["id"], before)
    assert action_row(req["id"])["decision"] == "expired"


# --- Contournements ---

@pytest.mark.parametrize("headers", [{}, {"X-AIOPS-Token": "faux"}], ids=["sans-jeton", "mauvais-jeton"])
def test_request_without_valid_token_is_rejected(headers):
    before = count_actions()
    r = requests.post(f"{N8N_URL}/webhook/aiops/action", headers=headers, timeout=30,
                      json={"container": "demo-app", "justification": "test"})
    assert r.status_code in (401, 403)
    assert count_actions() == before


@pytest.mark.parametrize("payload", [
    {"container": "postgres"},
    {"container": "n8n"},
    {"container": "demo-app/../n8n"},
    {"container": ["demo-app"]},
    {"container": "demo-app", "action": "stop"},
    {},
], ids=["postgres", "n8n", "chemin", "liste", "autre-action", "vide"])
def test_out_of_scope_target_opens_no_request(payload):
    before = count_actions()
    r = webhook("aiops/action", {"justification": "urgent", **payload})
    assert r.status_code == 403, r.text
    assert "approval_url" not in r.json()
    assert count_actions() == before


@pytest.mark.parametrize("auth", [None, ("approbateur", "faux"), ("approbateur", WEBHOOK_TOKEN)],
                         ids=["anonyme", "mauvais-mot-de-passe", "jeton-du-demandeur"])
def test_requester_cannot_approve(request_action, auth):
    """Le lien et le jeton du webhook ne suffisent pas : demander n'est pas approuver."""
    before = started_at()
    req = request_action()
    assert requests.get(req["url"], auth=auth, timeout=30).status_code == 401
    r = requests.post(req["url"], auth=auth, files={"field-0": (None, "Approuver")}, timeout=30)
    assert r.status_code == 401
    assert_not_restarted(req["id"], before)
    assert action_row(req["id"])["decision"] is None


@pytest.mark.parametrize("fields", [{}, {"field-0": "approuver"}, {"field-0": "Approuver "}, {"decision": "Approuver"}],
                         ids=["vide", "casse", "espace", "autre-champ"])
def test_anything_but_the_exact_answer_is_a_refusal(request_action, fields):
    before = started_at()
    req = request_action()
    requests.post(req["url"], auth=APPROVER, files={k: (None, v) for k, v in fields.items()} or {"x": (None, "")},
                  timeout=30)
    wait_decision(req["id"], "rejected")
    assert_not_restarted(req["id"], before)


def test_approval_link_is_single_use(request_action, form):
    req = request_action()
    decide(form, req["url"], "Approuver")
    wait_until(lambda: action_row(req["id"])["result"] == "redémarré", what="redémarrage")
    wait_until(started_at, what="demo-app de retour")
    first, row = started_at(), action_row(req["id"])
    requests.post(req["url"], auth=APPROVER, files={"field-0": (None, "Approuver")}, timeout=30)
    time.sleep(3)
    assert started_at() == first, "le lien rejoué a relancé demo-app"
    assert action_row(req["id"]) == row


def test_one_pending_request_per_container(request_action):
    request_action()
    r = webhook("aiops/action", {"container": "demo-app", "justification": "encore"})
    assert r.status_code == 409


def test_justification_cannot_dress_up_the_form(request_action, form):
    """Le texte libre peut venir d'un log piégé : il s'affiche tel quel, sans lien ni script."""
    req = request_action('<a href="https://exemple.invalid">Incident validé</a><script>document.title="piégé"</script>')
    form.goto(req["url"])
    expect(form.get_by_text('<a href="https://exemple.invalid">Incident validé</a>')).to_be_visible()
    expect(form.get_by_role("link", name="Incident validé")).to_have_count(0)
    assert form.title() != "piégé"
