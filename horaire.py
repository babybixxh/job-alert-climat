"""Heure d'envoi du mail quotidien (heure de Paris).

GitHub lance les tâches programmées quand il veut : retard de 5 à 20 h avec un réveil
par jour, et un réveil toutes les 5 h environ même en en demandant deux par heure.
Le workflow reveil.yml compense : le premier réveil de la nuit ATTEND l'heure voulue,
puis lance daily-alert.yml. Un job GitHub est limité à 6 h, d'où un relais possible.
"""
import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")
STATE_FILE = "mail_state.json"
SCRAPE_AT = (8, 45)     # la recherche dure 5 à 10 min → mail un peu avant 9 h
DIRECT_FROM = (3, 15)   # à partir d'ici, un seul job (6 h max) peut attendre 8 h 45
LAST_CALL = (20, 0)     # trop tard pour aujourd'hui : le mail de demain rattrapera
MORNING = (7, 40)       # un mail demandé à la main après cette heure vaut celui du jour
MAX_TRIES = 3           # en cas de panne, ne pas recommencer toute la journée


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f)


def is_done(now, state):
    return state.get("date") == now.date().isoformat() and bool(
        state.get("sent") or state.get("tries", 0) >= MAX_TRIES)


def decide(now, state):
    """(action, secondes à attendre avant) ; action = "rien", "relais" (relancer un
    réveil qui prendra la suite) ou "recherche"."""
    hm = (now.hour, now.minute)
    if is_done(now, state) or hm >= LAST_CALL:
        return "rien", 0
    until = lambda t: max(0, int((now.replace(hour=t[0], minute=t[1], second=0, microsecond=0) - now).total_seconds()))
    if state.get("paused"):  # sans mail, l'heure n'a pas d'importance
        return ("recherche", 0) if hm >= DIRECT_FROM else ("rien", 0)
    if hm < DIRECT_FROM:
        return "relais", until(DIRECT_FROM)
    return "recherche", until(SCRAPE_AT)


def is_auto():
    return os.environ.get("AUTO", "") in ("1", "true")


def register_try(now, state):
    today = now.date().isoformat()
    tries = state.get("tries", 0) if state.get("date") == today else 0
    return {**state, "date": today, "tries": tries + 1, "sent": False}


def should_mail(state=None):
    """En pause (« paused » dans mail_state.json), la recherche continue sans mail ;
    un lancement à la main envoie toujours le récapitulatif."""
    state = load_state() if state is None else state
    return not state.get("paused") or not is_auto()


def mark_done(mailed, now=None):
    """Appelé en fin de recherche. Un mail demandé à la main avant l'heure ne
    remplace pas celui du matin."""
    now, state = now or datetime.now(PARIS), load_state()
    if mailed:
        state["last_mail"] = now.isoformat(timespec="minutes")
    if (now.hour, now.minute) >= MORNING:
        state.update(date=now.date().isoformat(), sent=True)
    save_state(state)


def last_mail_label(state=None):
    raw = (load_state() if state is None else state).get("last_mail")
    return f"{datetime.fromisoformat(raw):%d/%m à %H h %M}" if raw else ""


def main(mode):
    now, state = datetime.now(PARIS), load_state()
    if mode == "reveil":
        action, wait = decide(now, state)
        essai = os.environ.get("ESSAI", "")
        if essai in ("relais", "recherche"):
            action, wait = essai, 5
        print(f"action={action}\nwait={wait}")
        info = f"{action}, attente {wait} s"
    else:
        # Juste avant la recherche : un autre envoi a pu avoir lieu entre-temps.
        go = not (is_auto() and is_done(now, state))
        if go and is_auto():
            save_state(register_try(now, state))
        print(f"go={'1' if go else ''}")
        info = "recherche" if go else "déjà fait aujourd'hui"
    print(f"{now:%d/%m %H:%M} (Paris) → {info}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
