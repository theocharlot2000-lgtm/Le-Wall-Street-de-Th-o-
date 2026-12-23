"""Notifications sur le téléphone avec ntfy (https://ntfy.sh) : gratuit, sans compte.

Réglage : le secret GitHub NTFY_TOPIC contient le nom du sujet auquel l'appli ntfy est abonnée.
Ce nom sert de mot de passe : toute personne qui le connaît peut lire les notifications et en envoyer.
Il ne doit donc jamais être écrit dans le code ni dans les journaux (dépôt public), et aucune
information sur le portefeuille ne doit passer par ici.

Les alertes de seuil passent par ici, sans e-mail. Sans ce secret, ou si ntfy est en panne, l'e-mail les remplace.
"""

import json
import os
import re
import time
import urllib.error
import urllib.request

NTFY_URL = os.environ.get("NTFY_URL", "").strip() or "https://ntfy.sh/"
MAX_MESSAGE_BYTES = 3800     # au-delà de 4096 octets, ntfy transforme le message en pièce jointe
RETRY_WAITS = (5, 15, 30)    # secondes ; ntfy limite le débit par adresse IP, et GitHub en partage


def _topic() -> str:
    """Nom du sujet, ou "" s'il est absent ou mal écrit. Accepte aussi l'adresse complète (https://ntfy.sh/mon-sujet)."""
    raw = os.environ.get("NTFY_TOPIC", "").strip().rstrip("/")
    if not raw:
        print("Notification téléphone : secret NTFY_TOPIC absent, un e-mail part à la place.")
        return ""
    topic = raw.rsplit("/", 1)[-1]
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", topic):
        print("Notification téléphone : NTFY_TOPIC mal écrit (lettres sans accent, chiffres, - et _ uniquement, 64 caractères maximum).")
        return ""
    return topic


def _shorten(text: str, max_bytes: int) -> str:
    data = text.encode("utf-8")
    if len(data) <= max_bytes:
        return text
    return data[: max_bytes - 3].decode("utf-8", errors="ignore").rstrip() + "…"


def send_push(title: str, message: str, click: str = "", priority: int = 4) -> bool:
    """Envoie une notification. Renvoie True si elle est partie ; ne lève jamais d'exception,
    pour que l'e-mail de secours puisse partir."""
    topic = _topic()
    if not topic:
        return False

    payload = {
        "topic": topic,
        "title": _shorten(title, 250),
        "message": _shorten(message, MAX_MESSAGE_BYTES),
        "priority": priority,  # 3 = normal, 4 = élevé (vibration longue), 5 = maximum
    }
    if click.startswith("https://"):
        payload["click"] = click  # page ouverte quand on touche la notification
    body = json.dumps(payload).encode("utf-8")

    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            req = urllib.request.Request(
                NTFY_URL,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                print(f"Notification téléphone envoyée (statut {resp.status}).")
                return True
        except urllib.error.HTTPError as e:
            reason = f"ntfy a répondu {e.code}"
            retry = e.code == 429 or e.code >= 500
        except Exception as e:
            reason = f"ntfy injoignable ({type(e).__name__})"
            retry = True
        if not retry or attempt == len(RETRY_WAITS):
            print(f"Notification téléphone non envoyée : {reason}. Un e-mail part à la place.")
            return False
        print(f"Notification téléphone : {reason}, nouvel essai dans {RETRY_WAITS[attempt]} s.")
        time.sleep(RETRY_WAITS[attempt])
    return False
