"""Styles et petits blocs partagés par les e-mails."""
import html

MONO = "font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;"
CELL = "padding: 7px 5px; border-top: 1px solid #1e293b; font-size: 12.5px;"
NUM = f"{CELL} {MONO} white-space: nowrap;"  # chiffres : jamais coupés en deux lignes sur téléphone
TH = "padding: 4px 5px; font-size: 10px; color: #94a3b8; text-transform: uppercase;"
NOTE = "font-size: 11px; line-height: 1.5; color: #64748b; margin-top: 8px;"
TEXT = "font-size: 12.5px; line-height: 1.55; color: #cbd5e1;"
WARN = "font-size: 12.5px; line-height: 1.5; color: #fde047; margin-top: 8px;"
PRIVATE = "#10b981"  # vert : blocs qui n'existent que dans l'e-mail de Théo


def logo(terminal_url: str, emoji: str) -> str:
    """Le logo, chargé depuis le terminal en ligne ; l'emoji le remplace si l'image n'est pas affichée."""
    if not terminal_url:
        return emoji
    src = html.escape(f"{terminal_url}icon-192.png", quote=True)
    return f'<img src="{src}" width="42" height="42" alt="{emoji}" style="width: 42px; height: 42px; vertical-align: middle; border: 0; margin-right: 6px;">'


def block(title: str, body: str, accent: str = "#facc15") -> str:
    return f"""
    <tr>
      <td>
        <div style="background-color: #0c1626; border: 1px solid {accent}; border-left: 5px solid {accent}; border-radius: 10px; padding: 16px 18px; margin-bottom: 16px;">
          <div style="font-size: 11px; font-weight: 800; letter-spacing: 1.5px; text-transform: uppercase; color: {accent}; {MONO} margin-bottom: 10px;">
            {title}
          </div>
          {body}
        </div>
      </td>
    </tr>
    """
