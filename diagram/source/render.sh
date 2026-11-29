#!/bin/sh
# Render the architecture diagram to an SVG that looks the same in every viewer.
#
#   usage:  diagram/source/render.sh <team_code>          (from anywhere)
#           diagram/source/render.sh <team_code> --watch  (live preview while editing)
#   writes: diagram/<team_code>_architecture.svg
#
# Why not just `d2 architecture.d2 out.svg`:
#   d2 sizes every box for the font it embeds in the SVG. Viewers that ignore embedded fonts
#   (image viewers, Inkscape, some previews) draw with their own sans font instead; if that
#   is wider, text runs past its box and is cut off. So:
#     1. lay the text out with DejaVu Sans (fonts/), one of the widest common sans fonts:
#        any fallback (Noto Sans, Arial, Verdana, ...) is the same width or narrower;
#     2. give d2's font rules a fallback (DejaVu Sans, Verdana, sans-serif) with the right
#        weight / style, so a viewer without the embedded font still draws bold as bold.
# Needs: d2 (https://d2lang.com), python3.
set -eu

[ $# -ge 1 ] || { echo "usage: $0 <team_code> [--watch]" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd)
OUT="$HERE/../$1_architecture.svg"
F="$HERE/fonts"

set -- "$@" ""
WATCH=$([ "$2" = "--watch" ] && echo "--watch" || true)

d2 $WATCH \
  --font-regular "$F/DejaVuSans.ttf" --font-bold "$F/DejaVuSans-Bold.ttf" \
  --font-semibold "$F/DejaVuSans-Bold.ttf" --font-italic "$F/DejaVuSans-Oblique.ttf" \
  --font-mono "$F/DejaVuSansMono.ttf" --font-mono-bold "$F/DejaVuSansMono-Bold.ttf" \
  --font-mono-semibold "$F/DejaVuSansMono-Bold.ttf" --font-mono-italic "$F/DejaVuSansMono-Oblique.ttf" \
  "$HERE/architecture.d2" "$OUT"

[ -n "$WATCH" ] && exit 0

python3 - "$OUT" <<'EOF'
import re, sys
path = sys.argv[1]
svg = open(path, encoding="utf-8").read()
SANS = '"DejaVu Sans", Verdana, sans-serif'
MONO = '"DejaVu Sans Mono", Menlo, Consolas, monospace'
extra = {
    "regular": (SANS, ""), "bold": (SANS, "font-weight: bold;"),
    "semibold": (SANS, "font-weight: bold;"), "italic": (SANS, "font-style: italic;"),
    "mono": (MONO, ""), "mono-bold": (MONO, "font-weight: bold;"),
    "mono-semibold": (MONO, "font-weight: bold;"), "mono-italic": (MONO, "font-style: italic;"),
}
def add_fallback(m):
    family, kind = m.group(1), m.group(2)
    fallback, style = extra.get(kind, (SANS, ""))
    return f'font-family: "{family}", {fallback};{style}'
svg, n = re.subn(r'font-family:\s*"(d2-\d+-font-([\w-]+))";', add_fallback, svg)
open(path, "w", encoding="utf-8").write(svg)
print(f"{path}: {n} font rules given a fallback")
EOF
