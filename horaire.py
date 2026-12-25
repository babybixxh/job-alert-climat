"""Heure d'envoi du mail quotidien (heure de Paris).

GitHub lance les tâches programmées avec un retard imprévisible (5 à 20 h observées).
Le workflow est donc réveillé toutes les 30 minutes et ce module décide : un seul
réveil par jour, à partir de WINDOW_START, lance la recherche ; les autres s'arrêtent.
"""
import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")
STATE_FILE = "mail_state.json"
WINDOW_START = (7, 40)  # un réveil arrivé avant est ignoré : un autre suivra
SCRAPE_AT = (8, 45)     # la recherche dure 5 à 10 min → mail un peu avant 9 h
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


def decide(now, state):
    """(lancer ?, secondes à attendre avant la recherche)."""
    if (now.hour, now.minute) < WINDOW_START:
        return False, 0
    if state.get("date") == now.date().isoformat():
        if state.get("sent") or state.get("tries", 0) >= MAX_TRIES:
            return False, 0
    target = now.replace(hour=SCRAPE_AT[0], minute=SCRAPE_AT[1], second=0, microsecond=0)
    return True, max(0, int((target - now).total_seconds()))


def register_try(now, state):
    today = now.date().isoformat()
    tries = state.get("tries", 0) if state.get("date") == today else 0
    return {**state, "date": today, "tries": tries + 1, "sent": False}


def should_mail(state=None):
    """En pause (« paused » dans mail_state.json), la recherche continue sans mail ;
    un lancement à la main envoie toujours le récapitulatif."""
    state = load_state() if state is None else state
    return not state.get("paused") or os.environ.get("GITHUB_EVENT_NAME") != "schedule"


def mark_done(mailed, now=None):
    """Appelé en fin de recherche. Un mail demandé à la main avant l'heure ne
    remplace pas celui du matin."""
    now, state = now or datetime.now(PARIS), load_state()
    if mailed:
        state["last_mail"] = now.isoformat(timespec="minutes")
    if (now.hour, now.minute) >= WINDOW_START:
        state.update(date=now.date().isoformat(), sent=True)
    save_state(state)


def last_mail_label(state=None):
    raw = (load_state() if state is None else state).get("last_mail")
    return f"{datetime.fromisoformat(raw):%d/%m à %H h %M}" if raw else ""


def main():
    now, state = datetime.now(PARIS), load_state()
    if os.environ.get("GITHUB_EVENT_NAME") == "schedule":
        go, wait = decide(now, state)
        if go:
            save_state(register_try(now, state))
    else:
        go, wait = True, 0  # lancement à la main : tout de suite
    print(f"{now:%d/%m %H:%M} (Paris) → {'recherche' if go else 'rien à faire'}, attente {wait} s", file=sys.stderr)
    print(f"go={'1' if go else ''}\nwait={wait}")


if __name__ == "__main__":
    main()
