"""Envoi des e-mails par Brevo : à toi d'abord, puis aux amis déclarés dans le secret EMAILS_AMIS.

Format du secret, une adresse par ligne, suivie si besoin de ce que l'ami reçoit :
    paul@exemple.fr                    -> les alertes en séance (par défaut)
    julie@exemple.fr : tout            -> alertes + e-mail du matin + bilan du dimanche
    marc@exemple.fr : alertes, bilan   -> au choix parmi : alertes, matin, bilan

Confidentialité (le dépôt et ses journaux sont publics) :
- les adresses ne vont ni dans le code, ni dans les journaux : on n'y écrit que des nombres ;
- chaque ami reçoit un e-mail séparé, il ne voit donc pas l'adresse des autres ;
- les versions destinées aux amis sont construites sans le portefeuille.
"""

import html
import json
import os
import re
import time
import urllib.error
import urllib.request
from urllib.parse import quote

GMAIL_USER = os.environ["GMAIL_USER"]
BREVO_API_KEY = os.environ["BREVO_API_KEY"]
BREVO_URL = "https://api.brevo.com/v3/smtp/email"
RETRY_WAITS = (5, 20)  # secondes, pour les envois aux amis

KINDS = ("alertes", "matin", "bilan")
_WORDS = {
    "alerte": ("alertes",), "alertes": ("alertes",),
    "matin": ("matin",),
    "bilan": ("bilan",), "dimanche": ("bilan",), "hebdo": ("bilan",),
    "tout": KINDS, "tous": KINDS, "toutes": KINDS,
}
_EMAIL = re.compile(r"[a-z0-9._%+'-]+@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}")


# --- Liste des amis ----------------------------------------------------------------

def parse_friends(raw: str) -> tuple[dict[str, tuple[str, ...]], list[str]]:
    """Renvoie ({adresse: e-mails reçus}, [mots ou adresses non reconnus]).

    Tolérant : adresses séparées par des retours à la ligne, virgules ou points-virgules, nom devant
    l'adresse (« Julie <julie@exemple.fr> »), majuscules.
    """
    choices: dict[str, set[str]] = {}
    unknown = []
    for line in raw.splitlines():
        current = None      # adresse à laquelle s'appliquent les mots qui suivent
        after_bad = False   # les options d'une adresse mal écrite ne sont pas des erreurs de plus
        for token in re.split(r"[\s,;:]+", line):
            word = token.strip("<>()[]\"'").rstrip(".").lower()
            if not word:
                continue
            if "@" in word:
                current = word if _EMAIL.fullmatch(word) else None
                after_bad = current is None
                if current:
                    choices.setdefault(current, set())
                else:
                    unknown.append(token)
            elif current and word in _WORDS:
                choices[current].update(_WORDS[word])
            elif current and word not in ("et", "->", "=", "-"):
                unknown.append(token)
            # sinon : nom placé avant l'adresse, ou options d'une adresse déjà signalée
    choices.pop(GMAIL_USER.strip().lower(), None)  # tu reçois déjà ta propre version
    friends = {email: tuple(k for k in KINDS if k in picked) or ("alertes",) for email, picked in choices.items()}
    return friends, unknown


def load_friends() -> tuple[dict[str, tuple[str, ...]], list[str]]:
    return parse_friends(os.environ.get("EMAILS_AMIS", ""))


def friends_for(kind: str) -> list[str]:
    """Adresses des amis abonnés à ce type d'e-mail."""
    friends, unknown = load_friends()
    if unknown:
        print(f"EMAILS_AMIS : {len(unknown)} élément(s) non reconnu(s) et ignoré(s). Le mode test des alertes t'en envoie le détail.")
    return [email for email, kinds in friends.items() if kind in kinds]


def is_scheduled() -> bool:
    """Vrai pour l'envoi programmé : lancé par le minuteur Google, ou à défaut par GitHub."""
    return os.environ.get("PROGRAMME", "").lower() == "true" or os.environ.get("GITHUB_EVENT_NAME") == "schedule"


def scheduled_friends(kind: str) -> list[str]:
    """Pour l'e-mail du matin et le bilan : les amis ne reçoivent que l'envoi programmé.
    Un lancement à la main ne leur envoie rien (et changer la liste depuis le terminal n'envoie rien à personne)."""
    friends = friends_for(kind)
    if friends and not is_scheduled():
        print(f"Lancement manuel : rien n'est envoyé aux {len(friends)} ami(s) abonné(s).")
        return []
    return friends


# --- Envoi -------------------------------------------------------------------------

def send_email(subject: str, html_content: str, sender_name: str, to: str = "") -> None:
    """Envoie un e-mail à une seule adresse, la tienne par défaut. Lève une exception en cas d'échec."""
    payload = {
        "sender": {"name": sender_name, "email": GMAIL_USER},
        "to": [{"email": to or GMAIL_USER}],
        "subject": subject,
        "htmlContent": html_content,
    }
    if to:
        # Brevo remplace une adresse d'expéditeur Gmail par une adresse technique :
        # sans ce champ, la réponse d'un ami pourrait se perdre.
        payload["replyTo"] = {"email": GMAIL_USER}

    req = urllib.request.Request(
        BREVO_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "accept": "application/json",
            "api-key": BREVO_API_KEY,
            "content-type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        if not to:
            print("Statut envoi Brevo :", resp.status)


def _send_to_friend(email: str, subject: str, html_content: str, sender_name: str) -> str:
    """Renvoie "" si l'e-mail est parti, sinon la raison de l'échec (sans l'adresse)."""
    for wait in (*RETRY_WAITS, None):
        try:
            send_email(subject, html_content, sender_name, to=email)
            return ""
        except urllib.error.HTTPError as e:
            reason = f"Brevo a répondu {e.code}"
            if e.code != 429 and e.code < 500:
                return reason  # adresse refusée, quota épuisé… : réessayer ne changerait rien
        except Exception as e:
            reason = f"Brevo injoignable ({type(e).__name__})"
        if wait is not None:
            time.sleep(wait)
    return reason


def send_to_friends(friends: list[str], subject: str, html_content: str, sender_name: str) -> int:
    """Un e-mail séparé par ami. Un échec n'empêche ni les autres envois, ni le tien. Renvoie le nombre d'envois réussis."""
    sent = 0
    for email in friends:
        problem = _send_to_friend(email, subject, html_content, sender_name)
        if problem:
            print(f"Un ami n'a pas pu être joint : {problem}.")
        else:
            sent += 1
    print(f"E-mail envoyé à {sent} ami(s) sur {len(friends)}.")
    return sent


def friend_footer(ai_signals: bool = False) -> str:
    """Pied de page des versions pour les amis : pourquoi ils reçoivent l'e-mail, et comment l'arrêter."""
    source = "Les signaux Acheter / Vendre sont générés par une IA, à titre indicatif" if ai_signals else "Information automatique"
    link = html.escape(f"mailto:{GMAIL_USER}?subject={quote('Stop les e-mails de Théo-ring & Trading')}", quote=True)
    return (
        "Tu reçois cet e-mail parce que Théo t'a ajouté à sa liste. "
        f'<a href="{link}" style="color: #94a3b8;">Demander à ne plus le recevoir</a><br />'
        f"{source} : ce n'est pas un conseil en investissement."
    )
