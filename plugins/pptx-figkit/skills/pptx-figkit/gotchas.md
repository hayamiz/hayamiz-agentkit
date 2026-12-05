# pptx-figkit gotchas

Lessons from real figure work. "LO" = LibreOffice (the preview); "PPT" = PowerPoint.

## LibreOffice preview vs PowerPoint

- **Line-end arrowheads.** LO draws them much larger than PPT does. When the exact look matters (paper
  figures), use `arrow(..., poly_head=True)`, which draws a filled triangle and shortens the line.
- **Hollow markers.** LO does not draw hollow (no-fill) markers in charts. Check them in PPT.
- **Vertical text.** Text with `eaVert` (vertical East Asian), such as a vertical axis title, can render
  broken in LO. Check it in PPT, or keep axis titles horizontal or rotated.
- **First baseline.** LO puts it a constant 0.247 mm below top + ascent. PPT's offset was never
  measured. When placing text on an exact baseline (paper figures), say which renderer you matched.
- **Missing real fonts.** Without them, LO substitutes. Japanese and Latin then render wider or
  narrower, and fit looks wrong. Judge fit only with the real fonts installed (`fc-match <family>`
  must name the family itself). Metric-compatible substitutes (e.g. Liberation for Times / Arial) keep
  the widths.
- **Latin–Japanese spacing.** LO adds automatic spacing between Latin and Japanese characters. The
  XML has no spaces. PPT may look tighter.
- **Theme shape styles.** `p:style` makes LO draw shadows or theme lines. `box`, `arrow` and `line`
  remove the effect, and every text colour is set explicitly (the style's text colour is white).
- **Hidden slides.** LO skips them in a plain PDF export, which shifts page numbers. `render` /
  `export_pdf` keep them (`ExportHiddenSlides`). `figkit.py pdf --no-hidden` drops them.
- **Horizontal bar charts.** They list categories bottom-up. `bar_chart(horizontal=True)` reverses the
  category axis and keeps the value axis at the bottom (`valAx/c:crosses=max`; python-pptx's
  `category_axis.crosses` does not write this).
- **Scatter series colours.** LO draws every scatter series in the same colour unless each has one.
  The chart helpers assign the theme accents.
- **Concurrent conversions.** Two LO conversions sharing the default profile make one of them silently
  output nothing. figkit gives every call its own `-env:UserInstallation` profile.

## Fonts and text

- **Pin the fonts on every run.** A theme font is not enough: with an empty East Asian slot, PPT shows
  the Latin font name for Japanese text. `save()` writes explicit `a:latin` / `a:ea` (and `lang`) into
  every `a:rPr`, `a:endParaRPr` and `a:defRPr`, charts included. `check()` verifies it.
- **Schema order.** `a:rPr` children must stay in schema order (… `latin`, `ea`, `cs`, `sym` …).
  `pin_fonts` inserts them in order.
- **Charts.** `chart.font` creates `c:txPr` with an 18 pt default. Set chart text sizes explicitly; the
  helpers do.
- **Text boxes are pre-sized.** python-pptx does not compute autofit sizes, so `tb()` pre-sizes the box
  from measured widths. PPT re-fits it on the first edit. Characters drawn with the East Asian font are
  the full-width ones plus the ambiguous-width ones above U+2000 (→ ≤ ①).
- **Shapes do not autofit.** `box()` keeps its size, so make it large enough for its text, or put the
  label in a separate `tb()`.

## python-pptx

- **Arrow ends.** `a:headEnd` is the start of the line; `a:tailEnd` is the end (the usual arrowhead).
- **No API for these.** Pattern fills, dashes and theme colours inside hand-built XML need direct XML
  (`pattern_fill`, `_color_el`).
- **Theme brightness.** 0.6 = lumMod 40 % / lumOff 60 % (a light tint); negative values darken
  (`tint(T.BACKGROUND_1, -0.15)` = light grey on a white theme).
- **Removing slides.** Drop the relationship as well as the `sldId`, and the section list
  (`make_template` does this). A hidden slide is `<p:sld show="0">` on the slide part, not on `sldId`.
- **Charts can be grouped.** `add_group_shape` accepts charts, so a figure is one pasteable group.

## Export

- **PDF checks.** Check the page size against the slide size, and that every font is embedded
  (`export_pdf` returns both).
- **Merging PDFs.** `qpdf --empty --pages a.pdf 1-7 b.pdf -- out.pdf` stays small; `pdfunite` can
  duplicate shared resources.
- **Comparing against a reference figure.** Render both at a high DPI and overlay them, or compare
  text positions with `pdftotext -bbox-layout`.
- **Reviewing previews.** Tell the reviewer the intended colours: a greyscale or low-DPI preview can
  mislead.
