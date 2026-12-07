"""
make_logo.py — builds Folio's logo as SVG files (the editable "masters").

    python tools/make_logo.py        -> v2 (current: eyes only, like Folio in the app)
    python tools/make_logo.py v1     -> v1 (the first version, with a smile)

Writes into assets/logo/<version>/:
    folio-icon-dark.svg    app icon, black background
    folio-icon-light.svg   app icon, white background
    folio-mark.svg         Folio alone, transparent background

Folio is drawn as a GLASS SPHERE lit from the top-left, in layers:
    1. body       gradient: light on top, deep ink-blue at the edges
    2. core       soft light inside the glass, behind the face
    3. fresnel    glass gets brighter at its edges (you look through more of it)
    4. rim        a thin bright line where light catches the top edge
    5. highlight  a soft blurred reflection + one tiny crisp glint
    6. face       eyes (and, in v1 only, a smile), slightly set INTO the glass
(A "caustic" — light gathered bottom-right — was tried and removed: on an
icon it competed with the face.)
Every value is a plain number: change it, run the script, look again.
"""

import math
import sys
from pathlib import Path

VERSION = sys.argv[1] if len(sys.argv) > 1 else "v2"
SMILE = VERSION == "v1"                    # v2 drops the smile: Folio speaks with his eyes, as in the app
OUT = Path(__file__).resolve().parent.parent / "assets" / "logo" / VERSION
S = 1024                                     # canvas size

# Folio's blues (same family as the app: #e8f8ff #72d8ff #01b8fe #0b3fc4)
LIGHT, SKY, BLUE, DEEP, INK = "#d6f4ff", "#5fd2ff", "#01b8fe", "#0b5be0", "#0a2c9e"

THEMES = {
    "dark": {"bg": "#060708", "border": "rgba(255,255,255,0.10)", "halo": 0.55},
    "light": {"bg": "#ffffff", "border": "rgba(0,0,0,0.07)", "halo": 0.2},
}


def squircle(size: int, n: float = 5.0, steps: int = 180) -> str:
    """App-icon shape: a superellipse |x|^n + |y|^n = 1 (smoother than rounded corners)."""
    r = size / 2
    pts = []
    for i in range(steps):
        t = 2 * math.pi * i / steps
        c, s = math.cos(t), math.sin(t)
        pts.append(f"{r + r * math.copysign(abs(c) ** (2 / n), c):.2f},{r + r * math.copysign(abs(s) ** (2 / n), s):.2f}")
    return "M" + " L".join(pts) + " Z"


def defs(cx, cy, r, halo):
    """Gradients and filters. Positions use real coordinates (userSpaceOnUse)
    so the light always sits in the same place on the sphere."""
    top = cy - r
    return f"""
  <defs>
    <clipPath id="body"><circle cx="{cx}" cy="{cy}" r="{r}"/></clipPath>

    <!-- 1. body: light source top-left -->
    <radialGradient id="g-body" gradientUnits="userSpaceOnUse" cx="{cx - r * 0.12}" cy="{top + r * 0.42}" r="{r * 1.55}">
      <stop offset="0" stop-color="{SKY}"/>
      <stop offset="0.22" stop-color="{BLUE}"/>
      <stop offset="0.55" stop-color="{DEEP}"/>
      <stop offset="1" stop-color="{INK}"/>
    </radialGradient>

    <!-- 3. fresnel: brighter towards the edge -->
    <radialGradient id="g-fresnel" gradientUnits="userSpaceOnUse" cx="{cx}" cy="{cy}" r="{r}">
      <stop offset="0.78" stop-color="#9fe4ff" stop-opacity="0"/>
      <stop offset="0.94" stop-color="#9fe4ff" stop-opacity="0.22"/>
      <stop offset="1" stop-color="#e2f7ff" stop-opacity="0.7"/>
    </radialGradient>

    <!-- 5. rim light: only along the top edge -->
    <linearGradient id="g-rimfade" gradientUnits="userSpaceOnUse" x1="0" y1="{top}" x2="0" y2="{top + r * 0.7}">
      <stop offset="0" stop-color="#fff" stop-opacity="1"/>
      <stop offset="1" stop-color="#fff" stop-opacity="0"/>
    </linearGradient>
    <mask id="m-rim"><rect width="{S}" height="{S * 2}" fill="url(#g-rimfade)"/></mask>

    <radialGradient id="g-soft" cx="0.5" cy="0.5" r="0.5">
      <stop offset="0" stop-color="#fff" stop-opacity="1"/>
      <stop offset="1" stop-color="#fff" stop-opacity="0"/>
    </radialGradient>

    <linearGradient id="g-eye" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="#e4f6ff"/>
    </linearGradient>

    <filter id="f-blur-xl" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="{r * 0.11}"/></filter>
    <filter id="f-blur-l" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="{r * 0.06}"/></filter>
    <filter id="f-blur-m" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="{r * 0.02}"/></filter>
    <filter id="f-blur-s" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="{max(1.2, r * 0.005)}"/></filter>
    <filter id="f-blur-glint" x="-60%" y="-60%" width="220%" height="220%"><feGaussianBlur stdDeviation="{max(1.5, r * 0.009)}"/></filter>
    <filter id="f-halo" x="-80%" y="-80%" width="260%" height="260%"><feGaussianBlur stdDeviation="{r * 0.16}"/></filter>
    <filter id="f-eyeglow" x="-60%" y="-60%" width="220%" height="220%">
      <feGaussianBlur in="SourceGraphic" stdDeviation="{r * 0.014}" result="b"/>
      <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
    </filter>
  </defs>
  <!-- glow Folio casts on the background -->
  <circle cx="{cx}" cy="{cy}" r="{r * 0.92}" fill="{BLUE}" opacity="{halo}" filter="url(#f-halo)"/>"""


def sphere(cx, cy, r, face, eyes_y, look=(0.0, 0.0)):
    """The glass sphere + face. face = size the face is drawn for (px).
    eyes_y = vertical centre of the eyes. look = glance offset (fraction of face)."""
    eye_w, eye_h, gap = face * 0.10, face * 0.19, face * 0.145
    ex, ey = cx + look[0] * face, eyes_y + look[1] * face
    smile_w, smile_y = face * 0.14, ey + eye_h * 0.64
    eyes = (f'<rect x="{ex - gap / 2 - eye_w}" y="{ey - eye_h / 2}" width="{eye_w}" height="{eye_h}" rx="{eye_w / 2}"/>'
            f'<rect x="{ex + gap / 2}" y="{ey - eye_h / 2}" width="{eye_w}" height="{eye_h}" rx="{eye_w / 2}"/>')
    smile = (f'<path d="M{ex - smile_w / 2} {smile_y} Q{ex} {smile_y + smile_w * 0.58} {ex + smile_w / 2} {smile_y}" '
             f'fill="none" stroke-width="{face * 0.032}" stroke-linecap="round"/>') if SMILE else ""

    return f"""
  <g clip-path="url(#body)">
    <!-- 1 body --><circle cx="{cx}" cy="{cy}" r="{r}" fill="url(#g-body)"/>
    <!-- 2 core: light inside the glass, behind the face -->
    <ellipse cx="{ex}" cy="{ey + face * 0.05}" rx="{face * 0.36}" ry="{face * 0.30}" fill="#bfeeff" opacity="0.34" filter="url(#f-blur-xl)"/>
    <!-- 3 fresnel --><circle cx="{cx}" cy="{cy}" r="{r}" fill="url(#g-fresnel)"/>
    <!-- 4 rim light along the top edge -->
    <circle cx="{cx}" cy="{cy}" r="{r - r * 0.012}" fill="none" stroke="#ffffff" stroke-width="{r * 0.012}"
            opacity="0.75" mask="url(#m-rim)" filter="url(#f-blur-s)"/>
    <!-- 5 highlight: soft reflection, then a tiny crisp glint -->
    <ellipse cx="{cx - r * 0.34}" cy="{cy - r * 0.66}" rx="{r * 0.46}" ry="{r * 0.22}" fill="url(#g-soft)" opacity="0.5"
             transform="rotate(-22 {cx - r * 0.34} {cy - r * 0.66})" filter="url(#f-blur-l)"/>
    <ellipse cx="{cx - r * 0.30}" cy="{cy - r * 0.84}" rx="{r * 0.075}" ry="{r * 0.028}" fill="#ffffff" opacity="0.82"
             transform="rotate(-18 {cx - r * 0.30} {cy - r * 0.84})" filter="url(#f-blur-glint)"/>
    <!-- 6 face, set into the glass: a faint shadow below, then the white -->
    <g fill="{INK}" stroke="{INK}" opacity="0.28" transform="translate(0 {face * 0.012})" filter="url(#f-blur-m)">{eyes}{smile}</g>
    <g fill="url(#g-eye)" stroke="#ffffff" filter="url(#f-eyeglow)">{eyes}{smile}</g>
  </g>"""


def icon(theme: str) -> str:
    t = THEMES[theme]
    shape = squircle(S)
    # Folio rises from the bottom; his dome and face are inside, his body bleeds out.
    r = S * 0.52
    top = S * 0.19
    cx, cy = S * 0.5, top + r
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {S} {S}" width="{S}" height="{S}">
  <!-- Folio — app icon, {theme} -->
  <clipPath id="shape"><path d="{shape}"/></clipPath>
  <g clip-path="url(#shape)">
    <rect width="{S}" height="{S}" fill="{t['bg']}"/>{defs(cx, cy, r, t['halo'])}{sphere(cx, cy, r, face=S * 0.84, eyes_y=top + r * 0.62, look=(0.03, -0.008))}
  </g>
  <path d="{shape}" fill="none" stroke="{t['border']}" stroke-width="2"/>
</svg>
"""


def mark() -> str:
    """Folio alone, whole sphere, transparent background."""
    r = S * 0.37
    cx = cy = S * 0.5
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {S} {S}" width="{S}" height="{S}">
  <!-- Folio — character mark -->{defs(cx, cy, r, 0.32)}{sphere(cx, cy, r, face=r * 2, eyes_y=cy - r * 0.08, look=(0.03, -0.008))}
</svg>
"""


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "folio-icon-dark.svg").write_text(icon("dark"), encoding="utf-8")
    (OUT / "folio-icon-light.svg").write_text(icon("light"), encoding="utf-8")
    (OUT / "folio-mark.svg").write_text(mark(), encoding="utf-8")
    print(f"Logos ({VERSION}) written to", OUT)
