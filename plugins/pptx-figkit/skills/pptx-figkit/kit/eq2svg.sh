#!/bin/bash
# Typeset an equation with XeLaTeX and convert it to SVG (glyphs as outlines) for pasting into slides.
# usage: eq2svg.sh BODY.tex OUT.svg [MAX_WIDTH=20cm] [PREVIEW.png]
#   BODY.tex holds only the equation, written as $\displaystyle ...$ (not \[ \], which spreads to the full
#   width). Several lines: $\displaystyle \begin{aligned} ... \end{aligned}$. The output is cropped to the
#   content (varwidth up to MAX_WIDTH). \note{...}, \ub{term}{note}, \ob{term}{note} add small grey notes.
# Environment (defaults in brackets):
#   FIGKIT_EQ_PT [28] body size in pt; FIGKIT_EQ_NOTE_PT [18] note size
#   FIGKIT_EQ_MAIN [STIXTwoText] FIGKIT_EQ_MATH [STIXTwoMath-Regular] FIGKIT_EQ_CJK [HaranoAjiGothic]
#     (OpenType file stems XeLaTeX can find; MAIN needs -Regular/-Bold/-Italic, CJK -Medium/-Bold)
#   FIGKIT_EQ_PREAMBLE  extra .tex input at the end of the preamble (colours, macros)
#   FIGKIT_TMP          directory for the temporary build
set -euo pipefail
kit=$(cd "$(dirname "$0")" && pwd)
# --- requirements: fail early with a clear message
missing=()
for c in xelatex pdftocairo pdfinfo ${4:+pdftoppm}; do command -v "$c" >/dev/null 2>&1 || missing+=("$c"); done
if [ ${#missing[@]} -gt 0 ]; then
    echo "eq2svg.sh: missing command(s): ${missing[*]}" >&2
    echo "  xelatex comes with TeX Live (e.g. texlive-xetex, texlive-lang-japanese);" >&2
    echo "  pdftocairo / pdfinfo / pdftoppm come with poppler-utils." >&2
    exit 1
fi
if command -v kpsewhich >/dev/null 2>&1; then
    main=${FIGKIT_EQ_MAIN:-STIXTwoText}; cjk=${FIGKIT_EQ_CJK:-HaranoAjiGothic}
    need=(standalone.cls amsmath.sty varwidth.sty xcolor.sty unicode-math.sty xeCJK.sty
          "$main-Regular.otf" "$main-Bold.otf" "$main-Italic.otf" "${FIGKIT_EQ_MATH:-STIXTwoMath-Regular}.otf"
          "$cjk-Medium.otf" "$cjk-Bold.otf")
    for f in "${need[@]}"; do kpsewhich "$f" >/dev/null 2>&1 || missing+=("$f"); done
    if [ ${#missing[@]} -gt 0 ]; then
        echo "eq2svg.sh: TeX cannot find: ${missing[*]}" >&2
        echo "  install the TeX Live packages that provide them (standalone, varwidth, unicode-math, xecjk," >&2
        echo "  stix2-otf, haranoaji), or point FIGKIT_EQ_MAIN / FIGKIT_EQ_MATH / FIGKIT_EQ_CJK at installed fonts." >&2
        exit 1
    fi
fi
body=$(realpath "$1"); out=$(realpath -m "$2"); W=${3:-20cm}; prev=${4:+$(realpath -m "$4")}
pre=${FIGKIT_EQ_PREAMBLE:+$(realpath "$FIGKIT_EQ_PREAMBLE")}
tmp=$(mktemp -d "${FIGKIT_TMP:-${TMPDIR:-/tmp}}/eq.XXXXXX"); trap 'rm -rf "$tmp"' EXIT
cp "$kit/eq_template.tex" "$tmp/eq.tex"
cd "$tmp"
defs="\\def\\EQW{$W}\\def\\EQBODY{$body}\\def\\EQPT{${FIGKIT_EQ_PT:-28}}\\def\\EQNOTEPT{${FIGKIT_EQ_NOTE_PT:-18}}"
defs+="\\def\\EQMAIN{${FIGKIT_EQ_MAIN:-STIXTwoText}}\\def\\EQMATH{${FIGKIT_EQ_MATH:-STIXTwoMath-Regular}}"
defs+="\\def\\EQCJK{${FIGKIT_EQ_CJK:-HaranoAjiGothic}}\\def\\EQPRE{$pre}"
xelatex -interaction=nonstopmode -halt-on-error "$defs\\input{eq.tex}" >log.txt 2>&1 || { tail -30 log.txt; exit 1; }
mkdir -p "$(dirname "$out")"
pdftocairo -svg eq.pdf "$out"
if [ -n "$prev" ]; then mkdir -p "$(dirname "$prev")"; pdftoppm -png -r 100 -singlefile eq.pdf "${prev%.png}"; fi
pdfinfo eq.pdf | awk '/Page size/{printf "size: %.1f x %.1f cm (%s x %s pt)\n", $3/72*2.54, $5/72*2.54, $3, $5}'
