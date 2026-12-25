"""Sources ajoutées en décembre 2026 + récupération du texte complet des offres.

Module autonome (il n'importe pas scraper.py) : chaque fonction `search_*`
renvoie une liste de dicts au format commun. Les filtres globaux (exclusions,
séniorité, tri IA) sont appliqués ensuite par scraper.py.
Les fonctions `parse_*` sont séparées du réseau pour pouvoir être testées.
"""
import email
import email.policy
import html as htmllib
import imaplib
import json
import os
import re
import warnings
from datetime import datetime, timedelta
from urllib.parse import quote_plus, urljoin, urlparse

import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning

warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "Chrome/124.0 Safari/537.36",
    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
}
FULL_TEXT_MAX = 2500  # caractères transmis à l'IA par offre


def _get(url, timeout=20):
    r = requests.get(url, headers=HEADERS, timeout=timeout)
    if r.status_code != 200:
        raise RuntimeError(f"HTTP {r.status_code}")
    return r


def _txt(node, sep=" "):
    return " ".join(node.get_text(sep, strip=True).split()) if node else ""


def html_to_text(value):
    """HTML (éventuellement échappé) → texte simple sur une ligne."""
    value = htmllib.unescape(value or "")
    if "<" in value:
        value = BeautifulSoup(value, "html.parser").get_text(" ")
    return " ".join(value.split())


def _job(title, company, location, url, source, **extra):
    return {"id": url, "title": title, "company": company or "N/A",
            "location": location or "France", "url": url, "description": "",
            "source": source, **extra}


def _run(source, pages, parser):
    """Lit chaque page, applique le parseur, dédoublonne par URL. Une page en
    erreur n'interrompt pas les autres."""
    jobs, seen = [], set()
    for url in pages:
        try:
            for j in parser(_get(url)):
                if j["url"] not in seen:
                    seen.add(j["url"])
                    jobs.append(j)
        except Exception as e:
            print(f"  {source} : échec {url[:80]} ({e})")
    print(f"  {source} → {len(jobs)} offre(s) en zone")
    return jobs


# ---------------------------------------------------------------- Emploi-Territorial
# Toute la France publie ici : on garde la PACA et les départements des autres
# villes acceptées (Paris, Lyon, Montpellier).
ET_DEPTS = {
    "bouches-du-rhône": "Bouches-du-Rhône", "var": "Var", "vaucluse": "Vaucluse",
    "alpes-maritimes": "Alpes-Maritimes", "hautes-alpes": "Hautes-Alpes",
    "alpes-de-haute-provence": "Alpes-de-Haute-Provence", "paris": "Paris",
    "rhône": "Rhône (Lyon)", "métropole de lyon": "Métropole de Lyon",
    "hérault": "Hérault (Montpellier)",
}
ET_PACA = {"bouches-du-rhône", "var", "vaucluse", "alpes-maritimes", "hautes-alpes",
           "alpes-de-haute-provence"}
ET_KEYWORDS = ["climat", "PCAET", "transition écologique", "transition énergétique",
               "développement durable", "risques naturels", "décarbonation", "résilience"]


def parse_emploi_territorial(html):
    soup, jobs = BeautifulSoup(html, "html.parser"), []
    for card in soup.select("div.detail-offres"):
        a = card.select_one("a.lien-details-offre")
        dept_el = card.select_one(".detail-offre-collectivite span.text-secondary")
        dept = _txt(dept_el).lower()
        if not a or dept not in ET_DEPTS:
            continue
        cats = {_txt(b) for b in card.select(".float-right .badge")} & {"A+", "A", "B", "C"}
        if cats == {"C"}:
            continue
        place = ET_DEPTS[dept] + (" — PACA" if dept in ET_PACA else "")
        jobs.append(_job(_txt(a), _txt(card.select_one(".detail-offre-collectivite a")), place,
                         urljoin("https://www.emploi-territorial.fr", a["href"]),
                         "Emploi-Territorial",
                         hint=f"Fonction publique territoriale, catégorie {'/'.join(sorted(cats)) or '?'}"))
    return jobs


def search_emploi_territorial():
    base = "https://www.emploi-territorial.fr/emploi-mobilite/?adv-search="
    return _run("Emploi-Territorial", [base + quote_plus(k) for k in ET_KEYWORDS],
                lambda r: parse_emploi_territorial(r.text))


# ---------------------------------------------------------------- Impactpool (ONU / OI)
_HUB_RE = re.compile(
    r"paris|marseille|france|brussels|bruxelles|geneva|genève|luxembourg|bonn|vienna|"
    r"copenhagen|rome\b|london|berlin|the hague|barcelona|madrid|nairobi|songdo|incheon|"
    r"remote|home[- ]based|multiple|europe", re.I)
_IMP_LEVEL_OUT = re.compile(r"\bP-?[567]\b|\bD-?[12]\b|intern(ship)?\b|volunteer|"
                            r"\bG-?\d\b|general service|director", re.I)


def parse_impactpool(html):
    soup, jobs = BeautifulSoup(html, "html.parser"), []
    for card in soup.select("div.job"):
        a, h3 = card.find("a", href=re.compile(r"^/jobs/\d+")), card.find("h3")
        if not a or not h3:
            continue
        parts = [_txt(d) for d in card.find_all(attrs={"type": "bodyEmphasis"})]
        title, org = _txt(h3), parts[0] if parts else ""
        level = parts[-1] if len(parts) > 1 else ""
        place = parts[1] if len(parts) > 2 else ""
        if _IMP_LEVEL_OUT.search(f"{title} {level}"):
            continue
        # Le Fonds vert pour le climat (Songdo) est une cible explicite.
        if not _HUB_RE.search(place) and "Green Climate Fund" not in org:
            continue
        jobs.append(_job(title, org, place or "International",
                         "https://www.impactpool.org" + a["href"], "Impactpool", hint=level))
    return jobs


def search_impactpool():
    base = "https://www.impactpool.org/search?q="
    pages = [base + quote_plus(q) + p for q in ("climate", "climate adaptation", "climate policy", "climate home based")
             for p in ("", "&page=2")]
    return _run("Impactpool", pages, lambda r: parse_impactpool(r.text))


# ---------------------------------------------------------------- EuroBrussels
def parse_eurobrussels(html):
    soup, jobs = BeautifulSoup(html, "html.parser"), []
    for li in soup.select("li.standardJobContainer, li.highlightedJobContainer"):
        a = li.select_one("h3 a[href*='/job_display/']")
        if not a:
            continue
        place, title = _txt(li.select_one(".location")), _txt(a)
        if re.search(r"trainee|intern(ship)?\b|stagiaire", title, re.I) or not _HUB_RE.search(place):
            continue
        jobs.append(_job(title, _txt(li.select_one(".companyName")), place,
                         urljoin("https://www.eurobrussels.com", a["href"]), "EuroBrussels",
                         salary=_txt(li.select_one(".salary")), hint=_txt(li.select_one("p"))[:400]))
    return jobs


def search_eurobrussels():
    return _run("EuroBrussels", ["https://www.eurobrussels.com/jobs/environment",
                                 "https://www.eurobrussels.com/jobs/energy"],
                lambda r: parse_eurobrussels(r.text))


# ---------------------------------------------------------------- Coordination SUD
def parse_coordination_sud(html):
    soup, jobs = BeautifulSoup(html, "html.parser"), []
    for art in soup.select("article.annonce"):
        a, zone = art.select_one("h3 a[href]"), _txt(art.select_one(".extra-header"))
        if not a or not re.search(r"france|europe|télétravail|monde", zone, re.I):
            continue
        jobs.append(_job(_txt(a), "ONG (Coordination SUD)", zone, a["href"], "Coordination SUD"))
    return jobs


def search_coordination_sud():
    base = "https://www.coordinationsud.org/espace-emploi/"
    return _run("Coordination SUD", [base, base + "page/2/", base + "page/3/"],
                lambda r: parse_coordination_sud(r.text))


# ---------------------------------------------------------------- Emploi-Environnement (RSS)
EE_REGIONS = re.compile(r"provence|ile-de-france|île-de-france|auvergne|occitanie", re.I)


def _fix_ee(text):
    """Le flux remplace « & » par « et » dans ses entités (« eteacute; » = é)."""
    return html_to_text(re.sub(r"et([a-zA-Z]{2,7};)", r"&\1", text or ""))


def parse_emploi_environnement(xml_bytes):
    soup, jobs = BeautifulSoup(xml_bytes, "html.parser"), []
    for item in soup.find_all("item"):
        region = _txt(item.find("region"))
        m = re.search(r"https://www\.emploi-environnement\.com/offre/[^\s<#]+", str(item))
        if not m or (region and not EE_REGIONS.search(region)):
            continue
        desc = _fix_ee(item.find("description").get_text() if item.find("description") else "")
        jobs.append(_job(_fix_ee(_txt(item.find("title"))), desc.split(" - ")[0][:60],
                         region or "France", m.group(0), "Emploi-Environnement"))
    return jobs


def search_emploi_environnement():
    return _run("Emploi-Environnement",
                ["https://www.emploi-environnement.com/fr/gestion_offre/rss.php4"],
                lambda r: parse_emploi_environnement(r.content))


# ---------------------------------------------------------------- SNCF (site carrières)
# Seules les 20 offres les plus récentes sont lisibles sans navigateur : le run
# quotidien suffit à voir passer la plupart des nouveautés.
CONSEIL_TITLE_RE = re.compile(
    r"consultant|consulting|\bconseil\b|strat[ée]gi|transformation|business analyst", re.I)


def parse_sncf(html):
    soup, jobs = BeautifulSoup(html, "html.parser"), []
    for a in soup.find_all("a", href=re.compile(r"^/nos-offres/\d+")):
        parts = [p.strip() for p in a.get_text("|", strip=True).split("|") if p.strip()]
        if len(parts) >= 3 and CONSEIL_TITLE_RE.search(parts[1]):
            jobs.append(_job(parts[1], parts[0], parts[2], "https://emploi.sncf.com" + a["href"],
                             "SNCF", company_watch=True))
    return jobs


def search_sncf():
    return _run("SNCF", ["https://emploi.sncf.com/nos-offres"], lambda r: parse_sncf(r.text))


# ---------------------------------------------------------------- Télétravail : Himalayas
# API publique qui précise les pays autorisés : `country=FR` ne renvoie que les
# offres faisables depuis la France (ou du monde entier).
HIMALAYAS_QUERIES = ["climate", "sustainability", "carbon", "climate risk", "climate policy",
                     "decarbonization", "ESG", "environmental", "climat", "resilience"]


def parse_himalayas(data):
    jobs = []
    for j in data.get("jobs", []):
        where = j.get("locationRestrictions") or []
        if where and "France" not in where:
            continue
        zone = "monde entier" if not where else "France" if where == ["France"] else "Europe"
        pay = ""
        if j.get("minSalary") and (j.get("salaryPeriod") or "annual") == "annual":
            pay = f"{j['minSalary'] // 1000}-{(j.get('maxSalary') or j['minSalary']) // 1000} k{j.get('currency') or ''}"
        jobs.append(_job(" ".join(j["title"].split()), j.get("companyName"), f"Télétravail — {zone}",
                         j.get("applicationLink") or j.get("guid"), "Himalayas", salary=pay,
                         hint="Télétravail ouvert à la France selon Himalayas",
                         full_text=html_to_text(j.get("description"))))
    return jobs


def search_himalayas():
    base = "https://himalayas.app/jobs/api/search?country=FR&q="
    return _run("Himalayas", [base + quote_plus(q) for q in HIMALAYAS_QUERIES],
                lambda r: parse_himalayas(r.json()))


# ---------------------------------------------------------------- climate.jobs (partie publique)
def parse_climate_jobs(html):
    soup, jobs = BeautifulSoup(html, "html.parser"), []
    for row in soup.select("article.cj-row"):
        a = row.select_one("a.cj-rt[href]")
        if not a:
            continue
        place, remote = _txt(row.select_one(".cj-loc")), row.select_one(".cj-re")
        if remote and not place:
            place = "monde entier"
        jobs.append(_job(_txt(a), _txt(row.select_one(".cj-rco")),
                         f"Télétravail — {place}" if remote else place,
                         urljoin("https://climate.jobs", a["href"]), "climate.jobs",
                         salary=_txt(row.select_one(".cj-sal")), hint=_txt(row.select_one(".cj-g2"))))
    return jobs


def search_climate_jobs():
    # Uniquement les pages « propres » autorisées par leur robots.txt.
    return _run("climate.jobs", ["https://climate.jobs/jobs/location/france",
                                 "https://climate.jobs/jobs/location/france/remote"],
                lambda r: parse_climate_jobs(r.text))


# ---------------------------------------------------------------- Makesense (télétravail total)
def parse_makesense(html):
    soup, jobs = BeautifulSoup(html, "html.parser"), []
    for a in soup.select("a.job__link[href]"):
        tags = [_txt(t) for t in a.select(".meta__tag")]
        if re.search(r"b[ée]n[ée]volat|stage|alternance|service civique|m[ée]c[ée]nat|associ[ée]|autres",
                     " ".join(tags), re.I) or not tags:
            continue
        place = next((t for t in tags if re.search(r"france|belgique|suisse|europe", t, re.I)), "France")
        jobs.append(_job(_txt(a.select_one(".job__title")), _txt(a.select_one(".job__company")),
                         f"Télétravail — {place}",
                         urljoin("https://jobs.makesense.org", a["href"].split("#")[0]), "Makesense",
                         hint="Affiché en télétravail total sur Makesense ; " + _txt(a.select_one(".job__mission"))[:200]))
    return jobs


def search_makesense():
    base = "https://jobs.makesense.org/fr/s/jobs/all?remote=full&s="
    return _run("Makesense", [base + quote_plus(q) for q in
                              ("climat", "carbone", "transition écologique", "environnement", "énergie")],
                lambda r: parse_makesense(r.text))


# ---------------------------------------------------------------- Sites carrières d'entreprises suivies
# Identité vérifiée une par une : beaucoup de noms courts tombent sur un homonyme
# (« ember » = bus écossais, « metron » = défense US, « reset » = société US).
ATS_BOARDS = [
    ("Quantis", "workable", "quantis"), ("Watershed", "ashby", "watershed"),
    ("Isometric", "ashby", "isometric"), ("Klim", "ashby", "klim"),
    ("Transport & Environment", "recruitee", "transportenvironment"),
    ("EcoVadis", "smartrecruiters", "ecovadis"),
]
_ATS_LOC_RE = re.compile(r"france|\bfr\b|paris|lyon|marseille|brussels|belgium|london|berlin|"
                         r"switzerland|zürich|zurich|lausanne|geneva|europe|emea|, (?:nl|es|de|be|it|pt)$", re.I)
_ATS_LOC_OUT = re.compile(r"united states|\busa?\b|canada|india|singapore|australia|poland", re.I)
ATS_URLS = {
    "workable": "https://apply.workable.com/api/v1/widget/accounts/{}?details=true",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
    "recruitee": "https://{}.recruitee.com/api/offers/",
    "smartrecruiters": "https://api.smartrecruiters.com/v1/companies/{}/postings?limit=100",
}


def parse_ats(kind, company, data, slug=""):
    rows = []
    if kind == "workable":
        for j in data.get("jobs", []):
            loc = ", ".join(x for x in (j.get("city"), j.get("country")) if x)
            rows.append((j["title"], loc, j["url"], j.get("description"), j.get("telecommuting")))
    elif kind == "ashby":
        for j in data.get("jobs", []):
            rows.append((j["title"], j.get("location") or "", j["jobUrl"],
                         j.get("descriptionPlain"), j.get("isRemote")))
    elif kind == "recruitee":
        for j in data.get("offers", []):
            rows.append((j["title"], j.get("location") or "", j["careers_url"],
                         j.get("description"), j.get("remote")))
    elif kind == "smartrecruiters":
        for j in data.get("content", []):
            loc = j.get("location") or {}
            country = {"fr": "France"}.get(loc.get("country"), loc.get("country") or "")
            rows.append((j["name"], ", ".join(x for x in (loc.get("city"), country) if x),
                         f"https://jobs.smartrecruiters.com/{slug or company}/{j['id']}", "",
                         loc.get("remote")))
    jobs = []
    for title, loc, url, desc, remote in rows:
        anywhere = remote and (not loc or "remote" in loc.lower())
        if _ATS_LOC_OUT.search(loc) or not (_ATS_LOC_RE.search(loc) or anywhere):
            continue
        if re.search(r"talent pool|general application|spontaneous|initiativ", title, re.I):
            continue
        jobs.append(_job(" ".join(title.split()), company,
                         f"{loc} (Remote)" if remote and "remote" not in loc.lower() else loc,
                         url, "Site carrières", company_watch=True,
                         full_text=html_to_text(desc)))
    return jobs


def search_ats_boards():
    jobs = []
    for company, kind, slug in ATS_BOARDS:
        try:
            found = parse_ats(kind, company, _get(ATS_URLS[kind].format(slug)).json(), slug)
            print(f"  Site carrières {company} → {len(found)} offre(s) Europe")
            jobs += found
        except Exception as e:
            print(f"  Site carrières {company} : échec ({e})")
    return jobs


# ---------------------------------------------------------------- Alertes e-mail (APEC, HelloWork…)
# Les sites qui refusent les robots envoient des alertes officielles par e-mail.
# On ne lit QUE le libellé Gmail dédié, en lecture seule, et QUE les expéditeurs
# connus ci-dessous.
ALERTS_LABEL = "alertes-emploi"
ALERTS_SENDERS = {
    "apec.fr": "APEC", "hellowork.com": "HelloWork", "cadremploi.fr": "Cadremploi",
    "welcometothejungle.com": "Welcome to the Jungle", "wttj.co": "Welcome to the Jungle",
    "climatebase.org": "Climatebase", "indeed.com": "Indeed", "linkedin.com": "LinkedIn",
}
_NAV_RE = re.compile(
    r"d[ée]sabonn|unsubscribe|pr[ée]f[ée]rence|g[ée]rer|modifier|mon (compte|espace|profil)|"
    r"voir (toutes|plus|les|l.offre|l.annonce)|view (all|job)|see all|cliquez|en ligne|navigateur|"
    r"mentions l[ée]gales|confidentialit|privacy|contact|aide\b|help|t[ée]l[ée]charg|facebook|"
    r"linkedin$|instagram|twitter|youtube|application|postuler|connexion|se connecter|cr[ée]er|"
    r"supprimer|alerte|conseils?$|actualit", re.I)


def alert_sender(from_header):
    domain = email.utils.parseaddr(from_header or "")[1].rpartition("@")[2].lower()
    for known, name in ALERTS_SENDERS.items():
        if domain == known or domain.endswith("." + known):
            return name
    return None


def parse_alert_email(html, source):
    """Extrait les offres d'un e-mail d'alerte : liens dont le texte ressemble à
    un intitulé ; le reste du bloc (entreprise, lieu…) sert de contexte à l'IA."""
    soup, by_url = BeautifulSoup(html, "html.parser"), {}
    for a in soup.find_all("a", href=re.compile(r"^https?://")):
        lines = [x for x in (" ".join(t.split()) for t in a.stripped_strings) if x]
        if not lines:
            continue
        title = lines[0]
        if not 8 <= len(title) <= 150 or _NAV_RE.search(title) or " " not in title:
            continue
        if a["href"] in by_url:
            continue
        block = a
        for _ in range(6):  # remonte au bloc de l'offre sans englober les voisines
            parent = block.parent
            if parent is None or len(_txt(parent)) > 600 or parent.name == "body":
                break
            block = parent
        context = [t for t in (" ".join(x.split()) for x in block.stripped_strings)
                   if t and t != title and not _NAV_RE.search(t)]
        by_url[a["href"]] = _job(title, context[0][:60] if context else "N/A",
                                 " · ".join(context[1:3])[:80] or "Voir l'annonce",
                                 a["href"], f"{source} (alerte mail)",
                                 full_text=" | ".join(context)[:800])
    return list(by_url.values())


def search_email_alerts():
    user, pwd = os.environ.get("GMAIL_USER", ""), os.environ.get("GMAIL_PASSWORD", "")
    if not user or not pwd:
        return []
    jobs, box = [], None
    try:
        box = imaplib.IMAP4_SSL("imap.gmail.com", timeout=30)
        box.login(user, pwd)
        status, _ = box.select(f'"{ALERTS_LABEL}"', readonly=True)
        if status != "OK":
            print(f"  Alertes mail : libellé Gmail « {ALERTS_LABEL} » absent → ignoré")
            return []
        since = (datetime.now() - timedelta(days=4)).strftime("%d-%b-%Y")
        ids = box.search(None, "SINCE", since)[1][0].split()[-60:]
        for num in ids:
            raw = box.fetch(num, "(BODY.PEEK[])")[1][0][1]
            msg = email.message_from_bytes(raw, policy=email.policy.default)
            source = alert_sender(msg["From"])
            body = msg.get_body(preferencelist=("html",))
            if source and body:
                jobs += parse_alert_email(body.get_content(), source)
        print(f"  Alertes mail → {len(ids)} message(s) lus, {len(jobs)} offre(s)")
    except Exception as e:
        print(f"  Alertes mail : lecture impossible ({type(e).__name__}: {str(e)[:100]})")
    finally:
        try:
            box and box.logout()
        except Exception:
            pass
    return jobs


# ---------------------------------------------------------------- Texte complet des offres
_PROFILE_RE = re.compile(r"profil (?:recherch|souhait|du candidat)|votre profil|exp[ée]rience|"
                         r"qualifications|requirements|what you.ll bring", re.I)


_REMOTE_RE = re.compile(r"t[ée]l[ée]travail|remote|home[- ]?(?:based|office)|[àa] distance|"
                        r"work from (?:home|anywhere)|hybrid|jours? (?:de|en) pr[ée]sentiel", re.I)


def remote_snippets(text, limit=450):
    """Passages parlant du télétravail : souvent en fin d'annonce, ils décident
    si le poste est vraiment 100 % à distance."""
    out, last = [], -1
    for m in _REMOTE_RE.finditer(text):
        if m.start() < last:
            continue
        last = m.end() + 90
        out.append(text[max(0, m.start() - 60):last].strip())
        if sum(map(len, out)) > limit:
            break
    return " / ".join(out)[:limit]


def condense(text, limit=FULL_TEXT_MAX):
    """Raccourcit une annonce sans perdre l'essentiel : le début (missions), le
    passage « profil / expérience » (souvent à la fin) et le télétravail."""
    text = re.sub(r"^.*?Synth[èe]se de l.offre", "", text or "", count=1).strip()
    if len(text) <= limit:
        return text
    head = int(limit * 0.6)
    m = _PROFILE_RE.search(text, head)
    start = m.start() if m else len(text) - (limit - head)
    out = f"{text[:head]} […] {text[start:start + limit - head]}"
    remote = remote_snippets(text)
    return f"{out} […] TÉLÉTRAVAIL : {remote}" if remote else out


def extract_job_text(html):
    """Texte de l'annonce : JSON-LD JobPosting si présent, sinon bloc LinkedIn,
    sinon contenu principal de la page."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all("script", type=re.compile("ld\\+json")):
        try:
            data = json.loads(tag.string or "", strict=False)
        except ValueError:
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack += node
            elif isinstance(node, dict):
                if node.get("@type") == "JobPosting" and node.get("description"):
                    extra = " ".join(str(node.get(k)) for k in ("employmentType", "experienceRequirements")
                                     if isinstance(node.get(k), str))
                    return " ".join((html_to_text(node["description"]) + " " + extra).split())
                stack += list(node.values())
    block = soup.find(class_=re.compile("show-more-less-html__markup"))
    if block:
        criteria = _txt(soup.find(class_=re.compile("description__job-criteria-list")))
        return " ".join(f"{criteria} {_txt(block)}".split())
    for tag in soup(["script", "style", "nav", "header", "footer", "form", "noscript"]):
        tag.decompose()
    main = soup.find("main") or soup.find("article") or soup.body
    return _txt(main)


# Pages protégées (CAPTCHA, anti-bot) ou liens de redirection : on n'insiste pas.
_NO_FETCH = ("adzuna.", "apec.fr", "hellowork.", "cadremploi.", "welcometothejungle.",
             "climatebase.", "indeed.")


def fetch_full_text(job, throttle=None):
    """Renvoie le texte de l'annonce, ou "" si indisponible."""
    url, host = job.get("url", ""), urlparse(job.get("url", "")).netloc.lower()
    if not host or any(h in host for h in _NO_FETCH) or "alerte mail" in job.get("source", ""):
        return ""
    try:
        if "linkedin.com" in host:
            m = re.search(r"(\d{8,})", url)
            if not m:
                return ""
            if throttle:
                throttle()
            url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{m.group(1)}"
        elif "smartrecruiters.com" in host:
            company, pid = urlparse(url).path.strip("/").split("/")[:2]
            data = _get(f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{pid}").json()
            sections = (data.get("jobAd") or {}).get("sections") or {}
            return html_to_text(" ".join((sections.get(k) or {}).get("text") or ""
                                         for k in ("jobDescription", "qualifications", "additionalInformation")))
        text = extract_job_text(_get(url, timeout=15).text)
        return text if len(text) > 200 else ""
    except Exception:
        return ""


ALL_SOURCES = [
    ("Emploi-Territorial", search_emploi_territorial), ("Impactpool", search_impactpool),
    ("EuroBrussels", search_eurobrussels), ("Coordination SUD", search_coordination_sud),
    ("Emploi-Environnement", search_emploi_environnement), ("SNCF", search_sncf),
    ("Himalayas", search_himalayas), ("climate.jobs", search_climate_jobs),
    ("Makesense", search_makesense),
    ("Site carrières", search_ats_boards), ("Alertes mail", search_email_alerts),
]
