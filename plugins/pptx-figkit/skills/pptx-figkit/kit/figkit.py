"""figkit: draw editable figures in PowerPoint (python-pptx) that match an existing deck.

Copy this kit into the project (e.g. ``src/kit/``) and import it from the figure scripts:

    import sys; sys.path.insert(0, "src/kit")
    from figkit import *
    configure(template="src/kit/template.pptx")      # made once with: python3 figkit.py template DECK.pptx
    prs, s = new_fig("Fig. 3 Overall architecture")
    b = box(s, 1.0, 1.6, 3.0, 0.8, fill=tint(T.ACCENT_1, 0.6), text="Tracker", size=16, bold=True)
    t = tb(s, 1.0, 2.6, "line 1\\nline 2", size=14)       # one text box, several lines
    a = arrow(s, 4.0, 2.0, 6.0, 2.0)
    group(s, [b, t, a], name="fig3")
    save(prs, "pptx/fig3.pptx")                          # pins fonts before saving
    render("pptx/fig3.pptx", "preview/fig3.png")         # LibreOffice preview

Coordinates and lengths are in the configured unit ("in" by default, or "mm" / "cm").
CLI: python3 figkit.py {template,palette,render,pdf,check} ...  (see --help)
"""
import argparse
import json
import os
import shutil
import subprocess
import tempfile
import unicodedata
import zipfile

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_MARKER_STYLE
from pptx.enum.dml import MSO_THEME_COLOR
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Cm, Inches, Mm, Pt

KIT = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------- configuration
CFG = {
    "template": os.environ.get("FIGKIT_TEMPLATE", os.path.join(KIT, "template.pptx")),
    "layout": None,          # layout name; None = a title-only layout (with title) or a blank one
    "latin": "Calibri",      # typeface written into every run's a:latin
    "ea": "メイリオ",          # typeface written into every run's a:ea (East Asian)
    "lang": "ja-JP",         # run language (altLang en-US); None = leave untouched
    "unit": "in",            # "in", "mm" or "cm"
    "emph": "FF0000",        # colour of [[emphasised]] text
}


def configure(**kw):
    """Set template, layout, latin, ea, lang, unit, emph (see CFG). Call once at the top of a figure script."""
    unknown = set(kw) - set(CFG)
    if unknown:
        raise KeyError(f"unknown option(s): {sorted(unknown)}")
    CFG.update(kw)
    _PIL_FONTS.clear()


def U(v):
    """A length in the configured unit -> EMU."""
    return {"in": Inches, "mm": Mm, "cm": Cm}[CFG["unit"]](v)


def _from_in(v):
    """Inches -> the configured unit."""
    return v * {"in": 1.0, "mm": 25.4, "cm": 2.54}[CFG["unit"]]


# ---------------------------------------------------------------- colours
class T:
    """Theme colour slots. Use them as-is or lighten/darken with tint()."""
    ACCENT_1, ACCENT_2, ACCENT_3 = MSO_THEME_COLOR.ACCENT_1, MSO_THEME_COLOR.ACCENT_2, MSO_THEME_COLOR.ACCENT_3
    ACCENT_4, ACCENT_5, ACCENT_6 = MSO_THEME_COLOR.ACCENT_4, MSO_THEME_COLOR.ACCENT_5, MSO_THEME_COLOR.ACCENT_6
    TEXT_1, TEXT_2 = MSO_THEME_COLOR.TEXT_1, MSO_THEME_COLOR.TEXT_2
    BACKGROUND_1, BACKGROUND_2 = MSO_THEME_COLOR.BACKGROUND_1, MSO_THEME_COLOR.BACKGROUND_2


_SCHEME = {MSO_THEME_COLOR.ACCENT_1: "accent1", MSO_THEME_COLOR.ACCENT_2: "accent2",
           MSO_THEME_COLOR.ACCENT_3: "accent3", MSO_THEME_COLOR.ACCENT_4: "accent4",
           MSO_THEME_COLOR.ACCENT_5: "accent5", MSO_THEME_COLOR.ACCENT_6: "accent6",
           MSO_THEME_COLOR.TEXT_1: "tx1", MSO_THEME_COLOR.TEXT_2: "tx2",
           MSO_THEME_COLOR.BACKGROUND_1: "bg1", MSO_THEME_COLOR.BACKGROUND_2: "bg2"}


def tint(theme, brightness=0.0):
    """A theme colour with PowerPoint's brightness: 0.6 = 60 % lighter (lumMod 40 % / lumOff 60 %),
    -0.25 = 25 % darker. tint(T.BACKGROUND_1, -0.15) is a light grey on a white-background theme."""
    return (theme, brightness)


def _apply_color(fmt_color, c):
    """c: None, an RGB hex string ("FF0000"), a theme slot (T.ACCENT_1) or tint(...)."""
    if c is None:
        return
    if isinstance(c, str):
        fmt_color.rgb = RGBColor.from_string(c)
        return
    theme, b = c if isinstance(c, tuple) else (c, 0.0)
    fmt_color.theme_color = theme
    if b:
        fmt_color.brightness = b


def _color_el(c):
    """The DrawingML colour element (a:srgbClr / a:schemeClr) for c, for XML built by hand."""
    if isinstance(c, str):
        el = etree.Element(qn("a:srgbClr"))
        el.set("val", c)
        return el
    theme, b = c if isinstance(c, tuple) else (c, 0.0)
    el = etree.Element(qn("a:schemeClr"))
    el.set("val", _SCHEME[theme])
    if b > 0:
        etree.SubElement(el, qn("a:lumMod")).set("val", str(int(round((1 - b) * 100000))))
        etree.SubElement(el, qn("a:lumOff")).set("val", str(int(round(b * 100000))))
    elif b < 0:
        etree.SubElement(el, qn("a:lumMod")).set("val", str(int(round((1 + b) * 100000))))
    return el


def palette(pptx_path=None):
    """The theme colours of a pptx (default: the template) as {"dk1": "000000", "accent1": "4F81BD", ...}."""
    path = pptx_path or CFG["template"]
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
    with zipfile.ZipFile(path) as z:
        themes = sorted(n for n in z.namelist() if n.startswith("ppt/theme/theme") and n.endswith(".xml"))
        rels = "ppt/slideMasters/_rels/slideMaster1.xml.rels"
        if rels in z.namelist():   # the first master's theme
            for r in etree.fromstring(z.read(rels)):
                if r.get("Type", "").endswith("/theme"):
                    themes = ["ppt/" + r.get("Target").replace("../", "")]
        root = etree.fromstring(z.read(themes[0]))
    out = {}
    for el in root.find(".//a:clrScheme", ns):
        val = el[0].get("val") if el[0].tag.endswith("srgbClr") else el[0].get("lastClr")
        out[etree.QName(el).localname] = val
    return out


# ---------------------------------------------------------------- deck
def make_template(deck_path, out_path):
    """Copy a deck without its slides: masters, layouts and theme only. The deck itself is not modified."""
    if os.path.abspath(deck_path) == os.path.abspath(out_path):
        raise ValueError("out_path must differ from the deck")
    prs = Presentation(deck_path)
    sld_ids = prs.slides._sldIdLst
    for sld_id in list(sld_ids):
        prs.part.drop_rel(sld_id.rId)
        sld_ids.remove(sld_id)
    ext_lst = prs.part._element.find(qn("p:extLst"))   # sections refer to the removed slides
    if ext_lst is not None:
        for ext in list(ext_lst):
            if ext.get("uri") == "{521415D9-36F7-43E2-AB2F-B90AF26B5E84}":
                ext_lst.remove(ext)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    prs.save(out_path)
    return out_path


_TITLE_TYPES = ("TITLE", "CENTER_TITLE")
_DECOR_TYPES = ("DATE", "FOOTER", "SLIDE_NUMBER")


def _ph_kinds(layout):
    return [str(ph.placeholder_format.type) for ph in layout.placeholders]


def _pick_layout(prs, title, name):
    layouts = list(prs.slide_layouts)
    if name:
        for l in layouts:
            if l.name == name:
                return l
        raise KeyError(f"layout {name!r} not found; have {[l.name for l in layouts]}")
    for l in layouts:
        kinds = [k for k in _ph_kinds(l) if not any(d in k for d in _DECOR_TYPES)]
        if title and len(kinds) == 1 and any(t in kinds[0] for t in _TITLE_TYPES):
            return l
        if not title and not kinds:
            return l
    return layouts[0]


def new_fig(title=None, layout=None, size=None):
    """A one-slide presentation from the template. title goes into the title placeholder (None = no title);
    every other placeholder is removed. size=(w, h) in the configured unit overrides the slide size
    (e.g. a paper's column width). Returns (prs, slide)."""
    prs = Presentation(CFG["template"])
    if size:
        prs.slide_width, prs.slide_height = U(size[0]), U(size[1])
    s = prs.slides.add_slide(_pick_layout(prs, title, layout or CFG["layout"]))
    for ph in list(s.placeholders):
        is_title = any(t in str(ph.placeholder_format.type) for t in _TITLE_TYPES)
        if is_title and title:
            ph.text_frame.text = title
        else:
            ph._element.getparent().remove(ph._element)
    return prs, s


def slide_size(prs):
    """(width, height) of the slides in the configured unit."""
    return _from_in(prs.slide_width / 914400), _from_in(prs.slide_height / 914400)


def save(prs, path):
    """Pin the fonts of every run (pin_fonts), then save. Always save through this, not prs.save()."""
    pin_fonts(prs)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    prs.save(path)
    return path


# ---------------------------------------------------------------- fonts
# A theme font alone is not enough: with an empty East Asian slot PowerPoint shows the Latin font name for
# Japanese text. So every character format (a:rPr, a:endParaRPr, a:defRPr) gets explicit a:latin and a:ea.
_RPR_TAGS = (qn("a:rPr"), qn("a:endParaRPr"), qn("a:defRPr"))
# children of CT_TextCharacterProperties must stay in schema order
_AFTER = {"a:latin": ("a:ea", "a:cs", "a:sym", "a:hlinkClick", "a:hlinkMouseOver", "a:rtl", "a:extLst"),
          "a:ea": ("a:cs", "a:sym", "a:hlinkClick", "a:hlinkMouseOver", "a:rtl", "a:extLst")}


def _set_typeface(rpr, tag, face):
    el = rpr.find(qn(tag))
    if el is None:
        el = etree.Element(qn(tag))
        succ = [x for x in (rpr.find(qn(t)) for t in _AFTER[tag]) if x is not None]
        if succ:
            succ[0].addprevious(el)
        else:
            rpr.append(el)
    for a in list(el.attrib):
        del el.attrib[a]
    el.set("typeface", face)


def _pin_tree(root):
    for r in root.iter(qn("a:r"), qn("a:fld")):       # runs without a format get one (rPr is the first child)
        if r.find(qn("a:rPr")) is None:
            r.insert(0, etree.Element(qn("a:rPr")))
    for rpr in root.iter(*_RPR_TAGS):
        _set_typeface(rpr, "a:latin", CFG["latin"])
        _set_typeface(rpr, "a:ea", CFG["ea"])
        if CFG["lang"] and (rpr.tag != qn("a:defRPr") or rpr.get("lang") is None):
            rpr.set("lang", CFG["lang"])
            rpr.set("altLang", "en-US")


def _iter_shapes(shapes):
    for shp in shapes:
        yield shp
        if shp.shape_type is not None and hasattr(shp, "shapes"):
            yield from _iter_shapes(shp.shapes)


def pin_fonts(prs):
    """Write the configured latin / ea typefaces into every run of every slide and chart."""
    for slide in prs.slides:
        _pin_tree(slide._element)
        for shp in _iter_shapes(slide.shapes):
            if getattr(shp, "has_chart", False) and shp.has_chart:
                shp.chart.font          # creates c:txPr if missing (it defaults to 18 pt: set sizes explicitly)
                _pin_tree(shp.chart._chartSpace)


def check_fonts(pptx_path):
    """Character formats (slides and charts) whose latin / ea typeface is missing or different. [] = all good."""
    bad = []
    with zipfile.ZipFile(pptx_path) as z:
        for n in z.namelist():
            if not (n.startswith("ppt/slides/slide") or n.startswith("ppt/charts/chart")) or not n.endswith(".xml"):
                continue
            root = etree.fromstring(z.read(n))
            for r in root.iter(qn("a:r")):
                if r.find(qn("a:rPr")) is None:
                    bad.append((n, "run without rPr", (r.findtext(qn("a:t")) or "")[:20]))
            for rpr in root.iter(*_RPR_TAGS):
                for tag, face in (("a:latin", CFG["latin"]), ("a:ea", CFG["ea"])):
                    el = rpr.find(qn(tag))
                    if el is None or el.get("typeface") != face:
                        bad.append((n, tag, el.get("typeface") if el is not None else None))
    return bad


# ---------------------------------------------------------------- text measurement
_PIL_FONTS = {}


def _font_file(family, bold):
    """(path, index) of the real font via fontconfig, or None when only a substitute is installed.
    Override with FIGKIT_FONT_LATIN / FIGKIT_FONT_EA (and *_BOLD) = path[:index]."""
    kind = "LATIN" if family == CFG["latin"] else "EA"
    env = os.environ.get(f"FIGKIT_FONT_{kind}{'_BOLD' if bold else ''}")
    if env:
        path, _, idx = env.partition(":")
        return path, int(idx or 0)
    try:
        out = subprocess.run(["fc-match", "-f", "%{file}\n%{index}\n%{family}",
                              f"{family}:weight={'bold' if bold else 'regular'}"],
                             capture_output=True, text=True, check=True).stdout.split("\n")
    except (OSError, subprocess.CalledProcessError):
        return None
    if len(out) < 3 or family.lower() not in [f.strip().lower() for f in out[2].split(",")]:
        return None                       # fontconfig fell back to another family: do not measure with it
    return out[0], int(out[1] or 0)


def _pil_font(family, bold=False):
    key = (family, bold)
    if key not in _PIL_FONTS:
        ft = None
        f = _font_file(family, bold)
        if f:
            try:
                from PIL import ImageFont
                ft = ImageFont.truetype(f[0], 1000, index=f[1])
            except Exception:
                ft = None
        _PIL_FONTS[key] = ft
    return _PIL_FONTS[key]


def _is_ea(ch):
    """Drawn with the East Asian font: full-width (W, F) and ambiguous-width characters above U+2000 (→ ≤ ①)."""
    w = unicodedata.east_asian_width(ch)
    return w in ("W", "F") or (w == "A" and ord(ch) > 0x2000)


def _guess_em(ch):
    """Fallback width (em) when the real fonts are not installed."""
    if _is_ea(ch):
        return 1.0
    if ch == " ":
        return 0.23
    if ch in "ilI.,:;|!'":
        return 0.25
    if ch in "mwMW":
        return 0.85
    if ch.isupper() or ch.isdigit():
        return 0.58
    return 0.48


def _line_em(ln, bold):
    ea, lat = _pil_font(CFG["ea"], bold), _pil_font(CFG["latin"], bold)
    if ea is None or lat is None:
        return sum(_guess_em(ch) for ch in ln)
    total, seg, seg_ea = 0.0, "", None
    for ch in ln + "\0":
        is_ea = _is_ea(ch) if ch != "\0" else None
        if seg and is_ea != seg_ea:
            total += (ea if seg_ea else lat).getlength(seg)
            seg = ""
        if ch != "\0":
            seg += ch
            seg_ea = is_ea
    return total / 1000.0


def _line_height_em(has_ea, bold):
    ft = _pil_font(CFG["ea"] if has_ea else CFG["latin"], bold)
    if ft is None:
        return 1.5 if has_ea else 1.22
    asc, desc = ft.getmetrics()
    return (asc + desc) / 1000.0


def text_size(text, size_pt, bold=False, line_spacing=1.0, inset=(0.1, 0.05)):
    """(width, height) of a text box holding text, in the configured unit, including the insets
    (inset = (left/right, top/bottom) in inches; python-pptx's default text-box insets).
    Measured with the real fonts when fontconfig finds them, else estimated."""
    lines = text.replace("[[", "").replace("]]", "").split("\n")
    w_in = max(_line_em(ln, bold) for ln in lines) * size_pt / 72.0 + 2 * inset[0]
    h_in = sum(_line_height_em(any(_is_ea(c) for c in ln), bold) for ln in lines) \
        * size_pt * line_spacing / 72.0 + 2 * inset[1]
    return _from_in(w_in), _from_in(h_in)


# ---------------------------------------------------------------- text
_ALIGN = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}


def _fill_runs(tf, text, size, bold, color, align, italic=False):
    """'\\n' starts a new paragraph inside the same frame; [[...]] is bold emphasis in CFG['emph']."""
    for i, line in enumerate(text.split("\n")):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = _ALIGN[align]
        parts, rest = [], line
        while "[[" in rest and "]]" in rest:
            a, b = rest.split("[[", 1)
            em, rest = b.split("]]", 1)
            parts += [(a, False), (em, True)]
        parts.append((rest, False))
        for seg, emph in parts:
            if not seg:
                continue
            r = p.add_run()
            r.text = seg
            f = r.font
            f.size = Pt(size)
            f.bold = True if emph else bold
            f.italic = italic
            _apply_color(f.color, CFG["emph"] if emph else color)


def tb(slide, x, y, text, size=16, bold=False, color="000000", align="l", anchor="tl", italic=False):
    """A free text label: one text box ('\\n' = new line in the same box), "resize shape to fit text"
    (spAutoFit), no wrapping, pre-sized from text_size(). anchor says what (x, y) is:
    'tl' 'tc' 'tr' 'cl' 'c' 'cr' 'bl' 'bc' 'br'. Returns the shape."""
    w, h = text_size(text, size, bold=bold)
    ax = {"l": 0, "c": 0.5, "r": 1}[anchor[-1] if anchor[-1] in "lcr" else "c"]
    ay = {"t": 0, "c": 0.5, "b": 1}[anchor[0] if anchor[0] in "tcb" else "c"]
    if anchor == "c":
        ax = ay = 0.5
    s = slide.shapes.add_textbox(U(x - ax * w), U(y - ay * h), U(w), U(h))
    tf = s.text_frame
    tf.word_wrap = False
    tf.auto_size = MSO_AUTO_SIZE.SHAPE_TO_FIT_TEXT
    _fill_runs(tf, text, size, bold, color, align, italic)
    return s


# ---------------------------------------------------------------- shapes
_SHAPES = {
    "rect": MSO_SHAPE.RECTANGLE, "round": MSO_SHAPE.ROUNDED_RECTANGLE,
    "disk": MSO_SHAPE.FLOWCHART_MAGNETIC_DISK, "ellipse": MSO_SHAPE.OVAL,
    "rarrow": MSO_SHAPE.RIGHT_ARROW, "darrow": MSO_SHAPE.DOWN_ARROW,
    "lrarrow": MSO_SHAPE.LEFT_RIGHT_ARROW, "pentagon": MSO_SHAPE.PENTAGON,
    "chevron": MSO_SHAPE.CHEVRON, "note": MSO_SHAPE.FOLDED_CORNER,
    "callout": MSO_SHAPE.RECTANGULAR_CALLOUT, "brace_r": MSO_SHAPE.RIGHT_BRACE,
    "brace_l": MSO_SHAPE.LEFT_BRACE, "triangle": MSO_SHAPE.ISOSCELES_TRIANGLE,
}


def _no_shadow(shape):
    """Drop the theme's default effects (shadow) that the shape style would apply."""
    spPr = shape._element.spPr
    if spPr.find(qn("a:effectLst")) is None:
        etree.SubElement(spPr, qn("a:effectLst"))
    st = shape._element.find(qn("p:style"))
    if st is not None and st.find(qn("a:effectRef")) is not None:
        st.find(qn("a:effectRef")).set("idx", "0")


def _dash(ln, dash):
    if dash:
        etree.SubElement(ln, qn("a:prstDash")).set("val", dash)


def box(slide, x, y, w, h, kind="rect", fill="FFFFFF", line="000000", line_w=1.0, dash=None,
        text=None, size=14, bold=False, color="000000", align="c", valign="m", corner=None, shadow=False):
    """A shape (top-left x, y; size w, h) for meaningful frames: parts, bands, states. Its size is fixed
    (no autofit), so make it large enough for its text. fill=None: no fill; line=None: no outline.
    dash: 'dash', 'sysDot', ... kind: a key of _SHAPES or an MSO_SHAPE member."""
    s = slide.shapes.add_shape(_SHAPES.get(kind, kind), U(x), U(y), U(w), U(h))
    if fill is None:
        s.fill.background()
    else:
        s.fill.solid()
        _apply_color(s.fill.fore_color, fill)
    if line is None:
        s.line.fill.background()
    else:
        s.line.width = Pt(line_w)
        _apply_color(s.line.color, line)
        _dash(s.line._get_or_add_ln(), dash)
    if kind == "round" and corner is not None:
        s.adjustments[0] = corner
    if not shadow:
        _no_shadow(s)
    tf = s.text_frame                       # the shape style's text colour is white: always set it
    tf.word_wrap = True
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.margin_left = tf.margin_right = Inches(0.05)
    tf.margin_top = tf.margin_bottom = Inches(0.02)
    tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}[valign]
    if text:
        _fill_runs(tf, text, size, bold, color, align)
    return s


def pattern_fill(shape, prst="wdUpDiag", fg=tint(T.BACKGROUND_1, -0.5), bg="FFFFFF"):
    """A pattern fill (hatching): prst = wdUpDiag, ltUpDiag, dkUpDiag, smGrid, pct20, ..."""
    spPr = shape._element.spPr
    for tag in ("a:solidFill", "a:noFill", "a:pattFill", "a:gradFill"):
        for e in spPr.findall(qn(tag)):
            spPr.remove(e)
    patt = etree.Element(qn("a:pattFill"))
    patt.set("prst", prst)
    for tagname, c in (("a:fgClr", fg), ("a:bgClr", bg)):
        etree.SubElement(patt, qn(tagname)).append(_color_el(c))
    spPr.find(qn("a:prstGeom")).addnext(patt)
    return shape


def arrow(slide, x1, y1, x2, y2, color="000000", width=1.5, head="triangle", tail=None, dash=None,
          poly_head=False, head_len=None, head_w=None):
    """A straight arrow from (x1, y1) to (x2, y2). head / tail: 'triangle' 'arrow' 'stealth' or None.
    LibreOffice draws line-end heads much larger than PowerPoint does; poly_head=True draws the head as a
    filled triangle instead (same in both), shortening the line to its base, and returns a group.
    head_len / head_w: the triangle's length and width in the configured unit (default 4.5 / 3.5 x line width)."""
    if not poly_head:
        c = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, U(x1), U(y1), U(x2), U(y2))
        _no_shadow(c)
        c.line.width = Pt(width)
        _apply_color(c.line.color, color)
        ln = c.line._get_or_add_ln()
        _dash(ln, dash)
        if tail:
            etree.SubElement(ln, qn("a:headEnd")).set("type", tail)
        if head:
            etree.SubElement(ln, qn("a:tailEnd")).set("type", head)
        return c
    L = head_len if head_len is not None else _from_in(width * 4.5 / 72)
    W = head_w if head_w is not None else _from_in(width * 3.5 / 72)
    dx, dy = x2 - x1, y2 - y1
    n = (dx * dx + dy * dy) ** 0.5
    ux, uy = dx / n, dy / n
    bx, by = x2 - ux * L, y2 - uy * L
    shaft = arrow(slide, x1, y1, bx, by, color=color, width=width, head=None, tail=tail, dash=dash)
    pts = [(x2, y2), (bx - uy * W / 2, by + ux * W / 2), (bx + uy * W / 2, by - ux * W / 2)]
    fb = slide.shapes.build_freeform(U(pts[0][0]), U(pts[0][1]), scale=1.0)
    fb.add_line_segments([(U(px), U(py)) for px, py in pts[1:]], close=True)
    tri = fb.convert_to_shape()
    tri.fill.solid()
    _apply_color(tri.fill.fore_color, color)
    tri.line.fill.background()
    _no_shadow(tri)
    return slide.shapes.add_group_shape([shaft, tri])


def line(slide, x1, y1, x2, y2, color="000000", width=1.0, dash=None):
    """A straight line (an arrow without heads)."""
    return arrow(slide, x1, y1, x2, y2, color=color, width=width, head=None, dash=dash)


def group(slide, shapes, name=None):
    """Group the figure's shapes (charts included) so it can be pasted into a deck as one object."""
    g = slide.shapes.add_group_shape(shapes)
    if name:
        g.name = name
    return g


# ---------------------------------------------------------------- charts (native PowerPoint charts)
def _style_chart(chart, size, legend, n_series, x_title, y_title, cat_ax, val_ax):
    chart.has_title = False
    chart.font.size = Pt(size)                   # explicit: c:txPr defaults to 18 pt
    chart.has_legend = legend if legend is not None else n_series > 1
    if chart.has_legend:
        chart.legend.position = XL_LEGEND_POSITION.TOP
        chart.legend.include_in_layout = False
        chart.legend.font.size = Pt(size)
    for ax, t in ((cat_ax, x_title), (val_ax, y_title)):
        ax.tick_labels.font.size = Pt(size)
        if t:
            ax.has_title = True
            ax.axis_title.text_frame.text = t
            ax.axis_title.text_frame.paragraphs[0].runs[0].font.size = Pt(size)
            ax.axis_title.text_frame.paragraphs[0].runs[0].font.bold = False
    val_ax.has_major_gridlines = False


_ACCENTS = [T.ACCENT_1, T.ACCENT_2, T.ACCENT_3, T.ACCENT_4, T.ACCENT_5, T.ACCENT_6]


def _series_colors(chart, colors, marker=False):
    """colors: one colour per series; None = the theme accents in order (LibreOffice otherwise draws every
    scatter series in the same colour)."""
    for ser, c in zip(chart.plots[0].series, colors or _ACCENTS):
        if c is None:
            continue
        fmt = ser.marker.format if marker else ser.format
        fmt.fill.solid()
        _apply_color(fmt.fill.fore_color, c)
        if marker:
            fmt.line.fill.background()


def bar_chart(slide, x, y, w, h, categories, series, horizontal=False, x_title=None, y_title=None,
              size=12, labels=True, number_format="0", colors=None, legend=None, gap_width=80):
    """A native clustered bar chart. series = {name: [values]} (one value per category).
    x_title / y_title: titles of the category / value axis. labels=True puts each bar's value on it.
    horizontal=True lists the first category at the top (reverses LibreOffice/PowerPoint's bottom-up order)."""
    cd = CategoryChartData()
    cd.categories = categories
    for name, vals in series.items():
        cd.add_series(name, vals)
    kind = XL_CHART_TYPE.BAR_CLUSTERED if horizontal else XL_CHART_TYPE.COLUMN_CLUSTERED
    gf = slide.shapes.add_chart(kind, U(x), U(y), U(w), U(h), cd)
    ch = gf.chart
    if horizontal:
        ch.category_axis.reverse_order = True
        # keep the value axis at the bottom: it crosses the (reversed) category axis at its maximum.
        # python-pptx's category_axis.crosses does not write this, so set valAx/c:crosses directly.
        ch.value_axis._element.find(qn("c:crosses")).set("val", "max")
    ch.plots[0].gap_width = gap_width
    if labels:
        ch.plots[0].has_data_labels = True
        dl = ch.plots[0].data_labels
        dl.number_format, dl.number_format_is_linked = number_format, False
        dl.font.size = Pt(size)
        dl.show_value = True
    _style_chart(ch, size, legend, len(series), x_title, y_title, ch.category_axis, ch.value_axis)
    _series_colors(ch, colors)
    return gf


def scatter_chart(slide, x, y, w, h, series, x_title=None, y_title=None, size=12, marker_size=7,
                  colors=None, legend=None, point_labels=None):
    """A native XY scatter chart (markers only). series = {name: [(x, y), ...]}.
    point_labels = {name: [text per point]} attaches a custom label to each point (it moves with the point)."""
    cd = XyChartData()
    for name, pts in series.items():
        s = cd.add_series(name)
        for px, py in pts:
            s.add_data_point(px, py)
    gf = slide.shapes.add_chart(XL_CHART_TYPE.XY_SCATTER, U(x), U(y), U(w), U(h), cd)
    ch = gf.chart
    for ser in ch.plots[0].series:
        ser.marker.style = XL_MARKER_STYLE.CIRCLE
        ser.marker.size = marker_size
        ser.format.line.fill.background()
    for ser, name in zip(ch.plots[0].series, series):
        for i, text in enumerate((point_labels or {}).get(name, [])):
            if text:
                tf = ser.points[i].data_label.text_frame
                tf.text = text
                tf.paragraphs[0].runs[0].font.size = Pt(size)
    _style_chart(ch, size, legend, len(series), x_title, y_title, ch.category_axis, ch.value_axis)
    _series_colors(ch, colors, marker=True)
    return gf


# ---------------------------------------------------------------- LibreOffice: preview and PDF
_HIDDEN = 'pdf:impress_pdf_Export:{"ExportHiddenSlides":{"type":"boolean","value":"true"}}'
_HINTS = {"soffice": "LibreOffice Impress (e.g. libreoffice-impress); or set FIGKIT_SOFFICE to its path",
          "pdftoppm": "poppler-utils", "pdfinfo": "poppler-utils", "pdffonts": "poppler-utils"}


def _require(*cmds):
    """Fail early, with what to install, when a command-line tool is missing."""
    missing = [c for c in cmds if shutil.which(c) is None]
    if missing:
        raise RuntimeError("figkit: missing command(s): " + ", ".join(missing) + "\n" + "\n".join(
            f"  {c}: {_HINTS.get(os.path.basename(c), 'install it or put it on PATH')}" for c in missing))


def _soffice_pdf(pptx_path, tmp, hidden=True):
    """Convert with a private LibreOffice profile (two conversions sharing the default profile make one
    of them silently produce nothing). Returns the PDF path inside tmp."""
    soffice = os.environ.get("FIGKIT_SOFFICE", "soffice")
    _require(soffice)
    src = os.path.join(tmp, "in.pptx")
    shutil.copy(pptx_path, src)
    cmd = [soffice, f"-env:UserInstallation=file://{tmp}/profile",
           "--headless", "--convert-to", _HIDDEN if hidden else "pdf", "--outdir", tmp, src]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   env={**os.environ, "HOME": tmp})
    pdf = os.path.join(tmp, "in.pdf")
    if not os.path.exists(pdf):
        raise RuntimeError(f"LibreOffice produced no PDF for {pptx_path}")
    return pdf


def _tmpdir():
    return tempfile.mkdtemp(prefix="figkit_", dir=os.environ.get("FIGKIT_TMP"))


def render(pptx_path, png_path, dpi=110, slide=1):
    """A PNG preview of one slide (1-based, hidden slides counted) via LibreOffice. LibreOffice differs from
    PowerPoint in places (see the skill's gotchas): judge fit with real fonts installed, and confirm
    critical details in PowerPoint."""
    _require("pdftoppm")
    tmp = _tmpdir()
    try:
        pdf = _soffice_pdf(pptx_path, tmp)
        os.makedirs(os.path.dirname(os.path.abspath(png_path)), exist_ok=True)
        subprocess.run(["pdftoppm", "-png", "-r", str(dpi), "-singlefile", "-f", str(slide), "-l", str(slide),
                        pdf, os.path.splitext(png_path)[0]], check=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return png_path


def export_pdf(pptx_path, pdf_path, hidden=True):
    """pptx -> PDF via LibreOffice (hidden=True keeps hidden slides, so page numbers match slide numbers).
    Returns {"page_size": "...", "fonts": [(name, embedded), ...]} from pdfinfo / pdffonts. For a paper,
    the PDF exported from PowerPoint stays the reference; this one is a stand-in and a check."""
    _require("pdfinfo", "pdffonts")
    tmp = _tmpdir()
    try:
        pdf = _soffice_pdf(pptx_path, tmp, hidden)
        os.makedirs(os.path.dirname(os.path.abspath(pdf_path)), exist_ok=True)
        shutil.copy(pdf, pdf_path)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    info = subprocess.run(["pdfinfo", pdf_path], capture_output=True, text=True).stdout
    size = next((l.split(":", 1)[1].strip() for l in info.splitlines() if l.startswith("Page size")), None)
    fonts = []
    for l in subprocess.run(["pdffonts", pdf_path], capture_output=True, text=True).stdout.splitlines()[2:]:
        f = l.split()
        if len(f) >= 5:
            fonts.append((f[0], f[-5]))
    return {"page_size": size, "fonts": fonts}


# ---------------------------------------------------------------- checks
def check_textboxes(pptx_path):
    """Text boxes (inside groups too) that are not "resize shape to fit text" (spAutoFit)."""
    bad = []

    def walk(shapes):
        for sh in shapes:
            if sh.shape_type == 6:          # group
                walk(sh.shapes)
            elif sh.shape_type == 17:       # text box
                bp = sh.text_frame._txBody.find(qn("a:bodyPr"))
                if bp.find(qn("a:spAutoFit")) is None:
                    bad.append(sh.name + ": " + sh.text_frame.text[:30])
    for s in Presentation(pptx_path).slides:
        walk(s.shapes)
    return bad


def check(pptx_path):
    """All checks: {"fonts": [...], "textboxes": [...]}; empty lists = pass."""
    return {"fonts": check_fonts(pptx_path), "textboxes": check_textboxes(pptx_path)}


# ---------------------------------------------------------------- CLI
def _main():
    ap = argparse.ArgumentParser(description="figkit helpers")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("template", help="copy a deck without its slides (masters, layouts, theme)")
    p.add_argument("deck"), p.add_argument("out", nargs="?", default=os.path.join(KIT, "template.pptx"))
    p = sub.add_parser("palette", help="print the theme colours and layouts of a pptx")
    p.add_argument("pptx", nargs="?")
    p = sub.add_parser("render", help="PNG preview of one slide via LibreOffice")
    p.add_argument("pptx"), p.add_argument("png")
    p.add_argument("--dpi", type=int, default=110), p.add_argument("--slide", type=int, default=1)
    p = sub.add_parser("pdf", help="PDF via LibreOffice; prints page size and fonts")
    p.add_argument("pptx"), p.add_argument("pdf", nargs="?")
    p.add_argument("--no-hidden", action="store_true", help="drop hidden slides")
    p = sub.add_parser("check", help="font pinning and text-box autofit checks")
    p.add_argument("pptx")
    p.add_argument("--latin"), p.add_argument("--ea")
    a = ap.parse_args()
    if a.cmd == "template":
        print(make_template(a.deck, a.out))
    elif a.cmd == "palette":
        path = a.pptx or CFG["template"]
        print(json.dumps(palette(path), indent=1))
        print("layouts:", [l.name for l in Presentation(path).slide_layouts])
    elif a.cmd == "render":
        print(render(a.pptx, a.png, a.dpi, a.slide))
    elif a.cmd == "pdf":
        print(json.dumps(export_pdf(a.pptx, a.pdf or os.path.splitext(a.pptx)[0] + ".pdf",
                                    hidden=not a.no_hidden), ensure_ascii=False, indent=1))
    elif a.cmd == "check":
        if a.latin:
            CFG["latin"] = a.latin
        if a.ea:
            CFG["ea"] = a.ea
        r = check(a.pptx)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        raise SystemExit(1 if any(r.values()) else 0)


if __name__ == "__main__":
    try:
        _main()
    except RuntimeError as e:            # missing tools and failed conversions: message, no traceback
        raise SystemExit(str(e))
