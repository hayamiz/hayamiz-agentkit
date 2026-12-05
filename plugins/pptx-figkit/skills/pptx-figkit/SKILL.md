---
name: pptx-figkit
description: "Draw editable figures in PowerPoint with python-pptx that match an existing deck's template and theme, or a paper's column width: explicit East Asian / Latin font pinning, text boxes sized from measured glyph widths, native charts, LibreOffice previews and PDF export, and equations as SVG. Use when making slide or paper figures as .pptx shapes (not images) to paste into a deck or a paper. For creating or editing whole decks, use the general pptx skill."
argument-hint: "[what to draw] [deck or template path]"
---

# pptx-figkit

A small python-pptx kit, `kit/figkit.py`, plus `kit/eq2svg.sh` for equations. It adds what the general
pptx skill does not cover:

- drawing figures in an existing deck's template and theme colours;
- pinning the East Asian and Latin fonts on every run;
- sizing text boxes from measured glyph widths;
- native charts;
- LibreOffice previews and PDF export, with the places where LibreOffice differs from PowerPoint.

**Taste is not encoded here.** Follow the user's own rules for slides and figures when they exist (for
example `~/.claude/rules/slides.md` and `figures.md`), and the design of the deck being matched.

## Requirements

Each part needs only its own tools, and fails early, saying what to install, when one is missing.

| Part | Needs |
|---|---|
| Drawing | `python-pptx`; `Pillow` and fontconfig (`fc-match`) to measure text |
| Previews and PDF | LibreOffice (`soffice`) and poppler-utils |
| Equations | XeLaTeX with standalone, varwidth, unicode-math, xeCJK, STIX Two and Harano Aji, plus poppler-utils |

Without `Pillow` or fontconfig, widths are estimated instead of measured.

## Setup (once per project)

1. **Copy the kit into the project** — `cp -r ${CLAUDE_SKILL_DIR}/kit <project>/src/kit`, or another
   place the user prefers.
   - Figure scripts import that copy, so they keep working after a plugin update.
   - Re-copy only when the user wants the newer kit.
2. **Make a template from the deck** —
   `python3 src/kit/figkit.py template <deck.pptx> src/kit/template.pptx`.
   - It keeps the masters, layouts and theme, and drops the slides.
   - Never edit the user's deck itself.
3. **Inspect the template** — `python3 src/kit/figkit.py palette src/kit/template.pptx` shows the theme
   colours and layout names. Use theme slots (`T.ACCENT_1`, `tint(T.ACCENT_1, 0.6)`) rather than RGB
   values, so figures follow the deck.
4. **Fonts.**
   - Defaults: Latin `Calibri`, East Asian `メイリオ`. Change them with
     `configure(latin=..., ea=...)`.
   - Text is measured with the real fonts when fontconfig finds them (`fc-match`). Override the paths
     with `FIGKIT_FONT_LATIN`, `FIGKIT_FONT_EA` (and `*_BOLD`) = `path[:index]`.
   - Without the real fonts, widths are estimated and previews use substitutes. Say so when reporting.
   - Never copy font files into a project or a repository: they are usually not redistributable.

## A figure script

One figure per script. `build()` returns one group, so another script, or a combined deck, can reuse it.

```python
import sys; sys.path.insert(0, "src/kit")
from figkit import *
configure(template="src/kit/template.pptx")          # unit="mm", latin=..., ea=..., lang=... as needed
TITLE = "Fig. 3 Overall architecture"

def build(s):
    b = box(s, 1.0, 1.6, 3.0, 0.8, fill=tint(T.ACCENT_1, 0.6), text="Tracker", size=16, bold=True)
    t = tb(s, 1.0, 2.6, "line 1\nline 2", size=14)   # one text box, several lines, autofit
    a = arrow(s, 4.0, 2.0, 6.0, 2.0)
    return group(s, [b, t, a], name=TITLE)

if __name__ == "__main__":
    prs, s = new_fig(TITLE)                          # title=None: no title placeholder
    build(s)
    out = save(prs, "pptx/fig3.pptx")                # pins fonts; never call prs.save()
    print(check(out))                                # {'fonts': [], 'textboxes': []} = pass
    render(out, "preview/fig3.png")
```

The API, with full docstrings in `figkit.py`:

| Area | Functions |
|---|---|
| Setup | `configure`, `new_fig(title, layout, size)`, `slide_size`, `make_template`, `palette` |
| Text | `tb` (free text box, `[[...]]` = emphasis), `text_size` |
| Shapes | `box` (fixed-size frame with text), `pattern_fill`, `arrow` (`poly_head=True` for LibreOffice-exact heads), `line`, `group` |
| Charts | `bar_chart` (with `horizontal=True` the first category is drawn at the top), `scatter_chart` (with `point_labels`) |
| Colours | `T`, `tint` |
| Output | `save`, `check`, `render`, `export_pdf` |

## Loop

1. Draw.
2. `save` and `check`: both lists must be empty.
3. `render`, then **Read the PNG**. Look for overlaps, overflow, clipped text and wrong arrow
   directions.
4. Fix and repeat.

Show the user the preview. Flag anything in [gotchas.md](gotchas.md) that only PowerPoint can confirm.
Read gotchas.md before the first render.

## Paper figures

- **Size.** `configure(unit="mm", latin="Times New Roman")` (or the paper's font), then
  `new_fig(None, size=(column_width_mm, height_mm))`. With the slide exactly as wide as the column, a
  7 pt label prints at 7 pt.
- **TeX points are not PDF points** — 252 TeX pt = 251.06 bp = 88.57 mm.
- **Arrows.** Use `arrow(..., poly_head=True)`.
- **Export.** `python3 src/kit/figkit.py pdf fig.pptx`, then check that the page size equals the slide
  size and that every font is embedded.
- The PDF exported from PowerPoint is the camera-ready reference. The LibreOffice PDF is a stand-in.

## Equations

`src/kit/eq2svg.sh body.tex out.svg [max-width] [preview.png]` typesets with XeLaTeX and writes an SVG
whose glyphs are outlines.

- Write the body as `$\displaystyle ...$`.
- `\ub{term}{note}` puts a small grey note under a term, and `\ob{term}{note}` puts one over it.
- Fonts, sizes and an extra preamble come from `FIGKIT_EQ_*` (see the script header).

## Notes

- **Temporary files.** LibreOffice runs with a private profile per call, so parallel renders are safe.
  Set `FIGKIT_TMP` to keep temporary files off synced folders.
- **Single-slide output.** `render(..., slide=N)` counts hidden slides, so N is the slide number. A
  figure file holds one slide.
- **Do not edit the deck.** Do not paste figures into the user's deck yourself unless asked: hand over the
  figure file and the preview.
