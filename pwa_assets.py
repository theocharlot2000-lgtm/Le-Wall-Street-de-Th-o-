import json
import os
import shutil

# Le logo (pièce d'or, taureau et courbe) est déjà dessiné dans le dossier « logo » :
# - icon.svg : version simplifiée, lisible en tout petit (titre du terminal, onglet du navigateur)
# - taureau.svg : le taureau qui grimpe, à droite du titre sur ordinateur (taureau-seul : sa forme, pour le reflet)
# - icon-192 / icon-512 : la pièce seule ; icon-app-* : la pièce sur fond bleu nuit, pour l'écran d'accueil
LOGO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo")
LOGO_FILES = ("icon.svg", "taureau.svg", "taureau-seul.svg", "icon-192.png", "icon-512.png", "icon-app-192.png", "icon-app-512.png")


def generate_pwa_assets(site_dir: str = "site") -> None:
    os.makedirs(site_dir, exist_ok=True)
    for name in LOGO_FILES:
        shutil.copyfile(os.path.join(LOGO_DIR, name), os.path.join(site_dir, name))

    manifest = {
        "name": "Golden Bull Trading",
        "short_name": "Golden Bull",
        "description": "Cross-Asset, fondamentaux, Radar X & Track Record IA",
        "start_url": "./",
        "scope": "./",
        "display": "standalone",
        "background_color": "#071221",
        "theme_color": "#071221",
        "orientation": "portrait-primary",
        "icons": [
            {"src": "icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "icon-app-192.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable"},
            {"src": "icon-app-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
            {"src": "icon.svg", "sizes": "any", "type": "image/svg+xml"},
        ],
    }
    with open(os.path.join(site_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
