import json
import os
import struct
import zlib


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    )


def _render_icon_png(size: int) -> bytes:
    bg = (7, 18, 33)        # #071221
    grid = (15, 31, 54)     # #0f1f36
    border = (161, 98, 7)   # #a16207
    bar = (24, 52, 86)      # #183456
    gold = (250, 204, 21)   # #facc15
    green = (74, 222, 128)  # #4ade80

    buf = bytearray(bytes(bg) * (size * size))

    def fill_rect(x0: float, y0: float, x1: float, y1: float, col: tuple[int, int, int]) -> None:
        ix0 = max(0, min(size, int(round(x0 * size))))
        iy0 = max(0, min(size, int(round(y0 * size))))
        ix1 = max(0, min(size, int(round(x1 * size))))
        iy1 = max(0, min(size, int(round(y1 * size))))
        if ix1 <= ix0 or iy1 <= iy0:
            return
        row = bytes(col) * (ix1 - ix0)
        for y in range(iy0, iy1):
            start = (y * size + ix0) * 3
            buf[start:start + len(row)] = row

    def draw_dot(cx: float, cy: float, radius: float, col: tuple[int, int, int]) -> None:
        icx, icy = int(round(cx * size)), int(round(cy * size))
        r = max(1, int(round(radius * size)))
        r2 = r * r
        c0, c1, c2 = col
        for dy in range(-r, r + 1):
            y = icy + dy
            if 0 <= y < size:
                for dx in range(-r, r + 1):
                    if dx * dx + dy * dy <= r2:
                        x = icx + dx
                        if 0 <= x < size:
                            idx = (y * size + x) * 3
                            buf[idx] = c0
                            buf[idx + 1] = c1
                            buf[idx + 2] = c2

    def draw_segment(x0: float, y0: float, x1: float, y1: float, radius: float, col: tuple[int, int, int]) -> None:
        steps = max(24, int(max(abs(x1 - x0), abs(y1 - y0)) * size * 1.5))
        for i in range(steps + 1):
            t = i / steps
            draw_dot(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, radius, col)

    # Grille subtile
    for p in (0.25, 0.50, 0.75):
        fill_rect(p, 0.08, p + 0.008, 0.92, grid)
        fill_rect(0.08, p, 0.92, p + 0.008, grid)

    # Cadre doré
    fill_rect(0.06, 0.06, 0.94, 0.085, border)
    fill_rect(0.06, 0.915, 0.94, 0.94, border)
    fill_rect(0.06, 0.06, 0.085, 0.94, border)
    fill_rect(0.915, 0.06, 0.94, 0.94, border)

    # Barres de fond
    fill_rect(0.18, 0.56, 0.30, 0.82, bar)
    fill_rect(0.44, 0.44, 0.56, 0.82, bar)
    fill_rect(0.70, 0.30, 0.82, 0.82, bar)

    # Courbe haussière dorée + point vert au sommet
    pts = [(0.16, 0.74), (0.38, 0.52), (0.54, 0.60), (0.82, 0.24)]
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        draw_segment(ax, ay, bx, by, 0.032, gold)
    draw_dot(0.82, 0.24, 0.055, green)

    stride = size * 3
    raw = b"".join(b"\x00" + bytes(buf[y * stride:(y + 1) * stride]) for y in range(size))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(raw, 6))
        + _png_chunk(b"IEND", b"")
    )


def generate_pwa_assets(site_dir: str = "site") -> None:
    os.makedirs(site_dir, exist_ok=True)

    svg = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">
  <rect width="512" height="512" rx="96" fill="#071221"/>
  <rect x="28" y="28" width="456" height="456" rx="72" fill="none" stroke="#a16207" stroke-width="10"/>
  <rect x="92" y="286" width="62" height="134" rx="10" fill="#183456"/>
  <rect x="225" y="225" width="62" height="195" rx="10" fill="#183456"/>
  <rect x="358" y="154" width="62" height="266" rx="10" fill="#183456"/>
  <polyline points="82,378 195,266 276,307 420,123" fill="none" stroke="#facc15" stroke-width="28" stroke-linecap="round" stroke-linejoin="round"/>
  <circle cx="420" cy="123" r="28" fill="#4ade80"/>
</svg>"""
    with open(os.path.join(site_dir, "icon.svg"), "w", encoding="utf-8") as f:
        f.write(svg)

    for sz in (192, 512):
        with open(os.path.join(site_dir, f"icon-{sz}.png"), "wb") as f:
            f.write(_render_icon_png(sz))

    manifest = {
        "name": "Le Terminal de Théo",
        "short_name": "Terminal Théo",
        "description": "Cross-Asset, fondamentaux, Radar X & Track Record IA",
        "start_url": "./",
        "scope": "./",
        "display": "standalone",
        "background_color": "#071221",
        "theme_color": "#071221",
        "orientation": "portrait-primary",
        "icons": [
            {"src": "icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
            {"src": "icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
            {"src": "icon.svg", "sizes": "any", "type": "image/svg+xml"},
        ],
    }
    with open(os.path.join(site_dir, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
