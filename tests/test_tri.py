"""Tests du tri et des lecteurs de sources (sans réseau).
Lancer : python -m pytest -q tests"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import scraper as s  # noqa: E402
import sources_plus as p  # noqa: E402

EXCL = list(s.EXCLUSIONS)


@pytest.fixture(autouse=True)
def isolated_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for k in ("CLAUDE_CODE_OAUTH_TOKEN", "GROQ_API_KEY", "GEMINI_API_KEY", "MISTRAL_API_KEY"):
        monkeypatch.delenv(k, raising=False)


def job(title, company="X", location="Marseille", source="LinkedIn", **k):
    return {"id": title, "title": title, "company": company, "location": location,
            "url": "https://ex.org/1", "description": "", "source": source, **k}


# ------------------------------------------------------------------ exclusions
@pytest.mark.parametrize("title", [
    "Chef de Projet – Services à l’Environnement International H/F",  # « intern »
    "Chargé de mission climat et communication",
    "Consultant décarbonation achats responsables",
    "Consultant comptabilité carbone",
    "Consultant senior énergie solaire et climat",
])
def test_titres_acceptes(title):
    assert not s.title_has_exclusion(title, EXCL)


@pytest.mark.parametrize("title", [
    "Stage consultant climat", "Alternance chargé de mission climat", "Data Science Internship",
    "Chargé de Communication Digitale", "Technicien génie climatique", "Canaliseur",
    "Chargé de travaux génie climatique", "Comptable", "Junior Climate Analyst",
])
def test_titres_exclus(title):
    assert s.title_has_exclusion(title, EXCL)


def test_rse():
    assert s.is_rse_title("Responsable RSE")
    assert not s.is_rse_title("Responsable RSE & Décarbonation")


@pytest.mark.parametrize("title,ok", [
    ("Chargé de mission PCAET", True), ("Analyste risques physiques", True), ("Consultant ACV", True),
    ("Expert GEMAPI inondations", True), ("Dessinateur génie climatique", False),
    ("Développeur Java", False)])
def test_signal_climat(title, ok):
    assert s.has_climate_signal(title) is ok


def test_conseil_interne():
    ok = p.CONSEIL_TITLE_RE.search
    assert ok("Consultant interne transformation") and ok("Chargé d'études stratégiques")
    assert not ok("Chargé d'études maintenance EALE")
    assert not ok("Conseiller clientèle voyageurs")


# ------------------------------------------------------------------ doublons
@pytest.mark.parametrize("a,b,n", [
    (("Programme Officer – Carbon Markets", "OECD-OCDE"), ("Programme Officer - Carbon Markets", "OECD"), 1),
    (("Consultant senior Industrie (CDI) - HF", "GreenFlex"), ("Consultant senior Industrie (CDI) - F/H", "GreenFlex"), 1),
    (("Chargé de mission climat", "Fonction publique"), ("Chargé de mission climat", "Ville de Marseille"), 1),
    (("Consultant climat", "Sami"), ("Consultant climat", "Samsic"), 2),
    (("Consultant climat", "EY"), ("Consultant climat", "EYSINES"), 2),
])
def test_doublons(a, b, n):
    assert len(s.deduplicate([job(*a), job(*b)])) == n


def test_doublon_garde_le_statut_cible():
    out = s.deduplicate([job("Climate Expert", "Greenly"),
                         job("Climate Expert", "Greenly SAS", company_watch=True, full_text="abc")])
    assert len(out) == 1 and out[0]["company_watch"] and out[0]["full_text"] == "abc"


def test_offres_publiques_de_lieux_differents_conservees():
    a = job("Chargé de mission climat", "Fonction publique", "Var")
    b = job("Chargé de mission climat", "Ville de Lyon", "Rhône")
    assert len(s.deduplicate([a, b])) == 2


# ------------------------------------------------------------------ santé
def test_sante_signale_une_source_jamais_vue():
    for _ in range(3):
        alerts = dict(s.update_source_health({"LinkedIn": 5}))
    assert alerts["Climatebase"] == 3 and "LinkedIn" not in alerts and "Open-C" not in alerts


# ------------------------------------------------------------------ IA
def fake_claude(monkeypatch, triage, judge):
    monkeypatch.setattr(s, "llm_config", lambda: ("claude-cli", "", "sonnet", "Claude"))
    monkeypatch.setattr(s.sources_plus, "fetch_full_text", lambda j, throttle=None: "missions climat " * 40)
    prompts = []

    def chat(prompt):
        prompts.append(prompt)
        return triage if prompt.startswith("Premier tri") else judge(prompt)
    monkeypatch.setattr(s, "_llm_chat", chat)
    return prompts


def test_tri_repeche_puis_lit_l_annonce(monkeypatch):
    verdict = [{"index": 0, "keep": True, "score": 82, "reason": "Pilote <b>PCAET</b>", "alerte": "CDD 8 mois"}]
    prompts = fake_claude(monkeypatch, "```json\n[0]\n```", lambda _: json.dumps(verdict))
    jobs = s.prefilter_jobs([job("Policy Analyst"), job("Comptable fournisseurs")])
    assert [j["title"] for j in jobs] == ["Policy Analyst"]
    kept = s.filter_jobs_with_ai(jobs)
    assert "missions climat" in prompts[-1]
    assert kept[0]["score"] == 82 and kept[0]["alert"] == "CDD 8 mois"
    html = s.section_html("T", "x", [dict(kept[0], is_new=True)], "#000")
    assert "Pilote &lt;b&gt;PCAET" in html and "CDD 8 mois" in html
    # 2e passage : tout vient du cache, aucun nouvel appel.
    n = len(prompts)
    again = s.filter_jobs_with_ai(s.prefilter_jobs([job("Policy Analyst"), job("Comptable fournisseurs")]))
    assert len(prompts) == n and again[0]["reason"].startswith("Pilote")


def test_tri_en_panne_revient_aux_mots_cles(monkeypatch):
    fake_claude(monkeypatch, "désolé", lambda _: "[]")
    jobs = s.prefilter_jobs([job("Policy Analyst"), job("Consultant climat")])
    assert [j["title"] for j in jobs] == ["Consultant climat"]


def test_offre_oubliee_par_l_ia_non_perdue(monkeypatch):
    fake_claude(monkeypatch, "[]", lambda _: '[{"index": 0, "keep": false, "reason": "x"}]')
    kept = s.filter_jobs_with_ai([job("Offre A"), job("Consultant climat senior")])
    assert [j["title"] for j in kept] == ["Consultant climat senior"] and kept[0]["ai_unverified"]


def test_condense_garde_le_profil():
    text = "Missions " + "a " * 3000 + "Profil recherché : 5 ans d'expérience" + " b" * 200
    out = p.condense(text)
    assert len(out) < 2600 and "5 ans d'expérience" in out and out.startswith("Missions")


# ------------------------------------------------------------------ lecteurs
def test_emploi_territorial():
    card = """<div class="detail-offres"><div class="float-right"><span class="badge">{cat}</span></div>
    <a class="lien-details-offre" href="/offre/o1-x">Chargé de mission PCAET</a>
    <div class="detail-offre-collectivite"><a href="#">CA Sud Sainte Baume</a>
    <span class="text-secondary">{dept}</span></div></div>"""
    html = card.format(cat="A", dept="Var") + card.format(cat="C", dept="Var") + card.format(cat="A", dept="Vendée")
    out = p.parse_emploi_territorial(html)
    assert len(out) == 1 and "PACA" in out[0]["location"] and "catégorie A" in out[0]["hint"]


def test_impactpool():
    card = """<div class="job"><a href="/jobs/{i}"><h3>{t}</h3><div type="bodyEmphasis">{o}</div>
    <div type="bodyEmphasis">{l}</div><div type="bodyEmphasis">{g}</div></a></div>"""
    rows = [(1, "Climate Policy Officer", "UNEP", "Paris", "P-3"), (2, "Climate Adviser", "UNFPA", "Bangkok", "P-3"),
            (3, "Climate Adviser", "UNEP", "Paris", "P-5"), (4, "Analyst", "GCF - Green Climate Fund", "Central", "F")]
    out = p.parse_impactpool("".join(card.format(i=i, t=t, o=o, l=l, g=g) for i, t, o, l, g in rows))
    assert [j["url"][-1] for j in out] == ["1", "4"]


def test_flux_emploi_environnement():
    xml = """<rss><channel><item><title>Chargeteacute; de mission climat</title>
    <link>https://www.emploi-environnement.com/offre/x-1.html#xtor=RSS-77</link>
    <description>ARTELIA - Un poste</description><region>Provence-Alpes-Côte d'Azur</region></item></channel></rss>"""
    out = p.parse_emploi_environnement(xml)
    assert out[0]["title"] == "Chargé de mission climat" and out[0]["company"] == "ARTELIA"
    assert out[0]["url"].endswith("x-1.html")


def test_ats_ecarte_les_lieux_hors_europe():
    data = {"jobs": [{"title": "Climate advisor", "location": loc, "jobUrl": "u" + loc, "isRemote": True}
                     for loc in ("London", "Mexico City", "Remote, United States", "Remote")]}
    assert [j["location"] for j in p.parse_ats("ashby", "W", data)] == ["London (Remote)", "Remote"]


def test_texte_json_ld():
    html = """<script type="application/ld+json">{"@graph":[{"@type":"JobPosting",
    "description":"&lt;p&gt;Piloter le PCAET&lt;/p&gt;"}]}</script>"""
    assert p.extract_job_text(html) == "Piloter le PCAET"


def test_alerte_mail():
    html = """<table><tr><td><a href="https://t.apec.fr/1"><b>Consultant climat senior F/H</b></a>
    <p>Carbone 4</p><p>Paris 09 - 75</p><a href="https://t.apec.fr/1b">Voir l'offre</a></td></tr>
    <tr><td><a href="https://t.apec.fr/2">Chef de projet décarbonation</a><p>Ortec</p><p>Marseille</p></td></tr>
    <tr><td><a href="https://t.apec.fr/x">Gérer mes alertes</a> <a href="https://t.apec.fr/y">Se désabonner ici</a>
    </td></tr></table>"""
    out = p.parse_alert_email(html, "APEC")
    assert [j["title"] for j in out] == ["Consultant climat senior F/H", "Chef de projet décarbonation"]


def test_expediteurs_alertes():
    assert p.alert_sender("Apec <offres@diffusion.apec.fr>") == "APEC"
    assert p.alert_sender("Faux <x@apec.fr.evil.com>") is None
    assert p.alert_sender("Faux <x@notapec.fr>") is None


def test_employeur_public_extrait_du_titre():
    assert s.split_public_title("Chef de projet eau et climat - S.M. DU BASSIN DES SORGUES") == (
        "Chef de projet eau et climat", "S.M. DU BASSIN DES SORGUES")
    assert s.split_public_title("Chargé de mission climat - air - énergie")[1] == "Fonction publique"


def test_linkedin_429_nouvelle_tentative(monkeypatch):
    calls = []

    class R:
        def __init__(self, code):
            self.status_code, self.text = code, ""

    def get(*a, **k):
        calls.append(1)
        return R(429)
    monkeypatch.setattr(s.requests, "get", get)
    monkeypatch.setattr(s.time, "sleep", lambda _: None)
    assert s.search_linkedin("climat", "Marseille") == [] and len(calls) == 2


# ------------------------------------------------------------------ télétravail
def test_himalayas_seulement_faisable_depuis_la_france():
    mk = lambda t, where: {"title": t, "companyName": "C", "locationRestrictions": where,
                           "applicationLink": "https://h/" + t, "description": "<p>x</p>"}
    out = p.parse_himalayas({"jobs": [mk("a", []), mk("b", ["France"]), mk("c", ["Belgium", "France"]),
                                      mk("d", ["United States"])]})
    assert [j["location"] for j in out] == ["Télétravail — monde entier", "Télétravail — France",
                                            "Télétravail — Europe"]


def test_climate_jobs():
    html = """<article class="cj-row"><a class="cj-rt" href="/company/x/y">Climate Analyst</a>
    <p class="cj-rco">350.org</p><span class="cj-loc">Europe</span><span class="cj-chip cj-re">Remote</span>
    <span class="cj-sal">€59K</span></article>"""
    out = p.parse_climate_jobs(html)[0]
    assert out["url"] == "https://climate.jobs/company/x/y" and out["location"] == "Télétravail — Europe"


def test_makesense_ecarte_benevolat():
    card = """<a class="job__link" href="/fr/jobs/{i}#s"><span class="job__company">C</span>
    <h3 class="job__title">T{i}</h3><div class="meta__tag">{c}</div><div class="meta__tag">Lyon, France</div></a>"""
    out = p.parse_makesense(card.format(i=1, c="CDI") + card.format(i=2, c="Bénévolat"))
    assert [j["title"] for j in out] == ["T1"] and out[0]["location"] == "Télétravail — Lyon, France"


def test_condense_garde_le_teletravail():
    text = "Missions " + "a " * 3000 + "Ce poste est ouvert en full remote depuis toute la France." + " b" * 1500
    assert "full remote depuis toute la France" in p.condense(text)


def test_section_teletravail_en_tete():
    a = job("Consultant A", location="Marseille", score=90, is_new=True, remote="partiel")
    b = job("Consultant B", "Ciblée", "Paris", score=60, is_new=True, remote="complet", company_watch=True)
    html = s.build_email([a, b], "https://x/feedback.html")
    assert html.index("Consultant B") < html.index("Consultant A") and html.count("Consultant B") == 1
    assert "100 % TÉLÉTRAVAIL" in html and "Hybride" in html


# ------------------------------------------------------------------ heure du mail
def test_un_seul_mail_par_jour_vers_9h():
    import horaire as h
    from datetime import datetime
    at = lambda hh, mm, d=26: datetime(2026, 12, d, hh, mm, tzinfo=h.PARIS)
    assert h.decide(at(3, 22), {}) == ("recherche", 5 * 3600 + 23 * 60)  # réveil réel du 26/12
    assert h.decide(at(0, 15), {}) == ("relais", 3 * 3600)
    assert h.decide(at(13, 0), {}) == ("recherche", 0)     # en retard : tout de suite
    assert h.decide(at(23, 11), {}) == ("rien", 0)         # trop tard pour aujourd'hui
    sent = {"date": "2026-12-26", "tries": 1, "sent": True}
    assert h.decide(at(9, 30), sent) == ("rien", 0)
    assert h.decide(at(3, 30, 27), sent)[0] == "recherche"  # le lendemain, on repart
    assert h.decide(at(3, 30), {"paused": True}) == ("recherche", 0)  # pause : pas d'attente
    for hh in range(24):  # aucune attente ne dépasse la limite de 6 h d'un job
        assert all(h.decide(at(hh, m), {})[1] <= 5.6 * 3600 for m in (0, 15, 30, 59))
    state = {}
    for _ in range(h.MAX_TRIES):
        assert not h.is_done(at(10, 0), state)
        state = h.register_try(at(10, 0), state)
    assert h.is_done(at(10, 0), state)                     # panne : on s'arrête


def test_mail_manuel_tot_ne_remplace_pas_celui_du_matin(tmp_path, monkeypatch):
    import horaire as h
    from datetime import datetime
    monkeypatch.chdir(tmp_path)
    h.mark_done(True, datetime(2026, 12, 26, 6, 0, tzinfo=h.PARIS))
    assert not h.load_state().get("sent") and h.last_mail_label() == "26/12 à 06 h 00"
    h.mark_done(False, datetime(2026, 12, 27, 8, 55, tzinfo=h.PARIS))  # en pause
    assert h.load_state()["sent"] and h.last_mail_label() == "26/12 à 06 h 00"


def test_pause_et_recap(monkeypatch):
    import horaire as h
    monkeypatch.setenv("AUTO", "1")
    assert h.should_mail({}) and not h.should_mail({"paused": True})
    from datetime import datetime
    kept = h.register_try(datetime(2026, 12, 26, 9, 0, tzinfo=h.PARIS), {"paused": True, "last_mail": "x"})
    assert kept["paused"] and kept["last_mail"] == "x"
    monkeypatch.setenv("AUTO", "")
    assert h.should_mail({"paused": True})


def test_rattrapage_depuis_le_dernier_mail():
    today = [job("Consultant A", is_new=False), job("Consultant B", is_new=False)]
    out = s.add_pending(today, [job("Consultant A", is_new=True), job("Consultant C", is_new=True)])
    assert [(j["title"], j["is_new"], j.get("absent", False)) for j in out] == [
        ("Consultant A", True, False), ("Consultant B", False, False), ("Consultant C", True, True)]
    assert "peut-être retirée" in s.build_email(out, "https://x/f.html")


def test_parcours_complet_pause_puis_recap(tmp_path, monkeypatch):
    """main() sans réseau : 2 jours en pause, puis « récap » à la main."""
    import horaire as h
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DRY_RUN", raising=False)
    found, mails, pings = [], [], []
    for name in [n for n in dir(s) if n.startswith("search_")]:
        monkeypatch.setattr(s, name, lambda *a, **k: [])
    monkeypatch.setattr(s.sources_plus, "ALL_SOURCES", [("Test", lambda: [dict(j) for j in found])])
    monkeypatch.setattr(s, "prefilter_jobs", lambda jobs: jobs)
    monkeypatch.setattr(s, "filter_jobs_with_ai", lambda jobs: jobs)
    monkeypatch.setattr(s, "llm_config", lambda: None)
    monkeypatch.setattr(s, "send_email", lambda html, n: mails.append(html))
    monkeypatch.setattr(s, "send_priority_alert",
                        lambda jobs: pings.append([j["title"] for j in jobs if j["is_new"]]))
    offer = lambda t: job(t, t + " SA", "Marseille", score=90)
    h.save_state({"paused": True, "last_mail": "2026-12-25T11:31+01:00"})

    monkeypatch.setenv("AUTO", "1")
    found[:] = [offer("Consultant climat Alpha")]
    s.main()
    found[:] = [offer("Consultant climat Beta")]
    s.main()
    assert mails == [] and pings == [["Consultant climat Alpha"], ["Consultant climat Beta"]]

    monkeypatch.setenv("AUTO", "")
    s.main()
    assert "Alpha" in mails[0] and "Beta" in mails[0] and "25/12 à 11 h 31" in mails[0]
    assert "peut-être retirée" in mails[0] and pings[-1] == []
    assert s.load_json(s.PENDING_FILE, None) == [] and h.load_state()["paused"]
    s.main()
    assert "Consultant climat Alpha" not in mails[1]  # déjà envoyé : pas répété


# ------------------------------------------------------------------ salaires
def test_salaire_annonce_prime_et_estimation_signalee(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    calls = []

    def fake(prompt):
        calls.append(prompt)
        return """[{"index":0,"bas":42,"haut":50,"unite":"an","devise":"€","source":"estimation","confiance":"bonne"},
        {"index":1,"bas":0.45,"haut":0.6,"unite":"jour","source":"estimation","confiance":"faible"},
        {"index":2,"bas":38,"haut":38,"unite":"an","source":"annonce"},
        {"index":3,"bas":42000,"haut":50000,"unite":"an","source":"estimation"}]"""
    monkeypatch.setattr(s, "llm_config", lambda: ("", "", "", "Claude"))
    monkeypatch.setattr(s, "_llm_chat", fake)
    monkeypatch.setattr(s, "enrich_jobs", lambda jobs: None)
    mk = lambda: [job(t, t, full_text="Rémunération : 38 000 € brut annuel") for t in "ABCD"] + [job("E", "E", salary="45 k€ – 50 k€")]
    jobs = mk()
    s.estimate_salaries(jobs)
    assert [s.pay_label(j)[0] for j in jobs] == [
        "💶 ≈ 42–50 k€ brut/an (estimé)", "💶 ≈ 450–600 €/jour (estimation incertaine)",
        "💰 38 k€ brut/an (annoncé)", "", "💰 45 k€ – 50 k€ (annoncé)"]
    s.estimate_salaries(mk())
    assert len(calls) == 1  # mémorisé : pas de second appel


def test_estimation_en_panne_ne_bloque_pas(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(s, "llm_config", lambda: ("", "", "", "Claude"))
    monkeypatch.setattr(s, "enrich_jobs", lambda jobs: None)
    monkeypatch.setattr(s, "_llm_chat", lambda prompt: 1 / 0)
    jobs = [job("A", "A")]
    s.estimate_salaries(jobs)
    assert s.pay_label(jobs[0])[0] == "" and s.load_json(s.SALARY_FILE, {}) == {}


def test_salaire_predit_par_adzuna_ignore():
    raw = {"salary_min": 45000, "salary_max": 50000}
    assert s._adzuna_salary({**raw, "salary_is_predicted": "1"}) == ""
    assert s._adzuna_salary({**raw, "salary_is_predicted": "0"}) == "45 k€ – 50 k€"


def test_annonce_seulement_si_les_chiffres_y_sont():
    pay = lambda lo, hi, unit="an": {"lo": lo, "hi": hi, "unit": unit, "stated": True}
    ok = s._check_stated(pay(45, 50), "Salaire 45-50k€ selon profil")
    assert ok["stated"] and not ok.get("from_only")
    assert s._check_stated(pay(31, 38), "entre 31 000 € et 38 000 € brut")["hi"] == 38
    assert s._check_stated(pay(31, 38), "À partir de 31 000 € brut")["from_only"]
    assert s._check_stated(pay(30, 36), "de 2 500 à 3 000 € brut mensuel")["stated"]
    assert not s._check_stated(pay(40, 48), "Poste de catégorie A, 35 h par semaine")["stated"]
