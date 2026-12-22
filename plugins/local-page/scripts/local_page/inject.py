"""Insert the client script tag into a page's HTML, before any of the page's own scripts."""
import re

CLIENT_TAG = '<script src="/_lp/client.js"></script>'
SKELETON = '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_HEAD = re.compile(r"<head\b[^>]*>", re.I)
_HTML = re.compile(r"<html\b[^>]*>", re.I)


def _find(pattern: "re.Pattern", text: str):
    """First match of pattern outside HTML comments."""
    pos = 0
    for c in _COMMENT.finditer(text):
        m = pattern.search(text, pos, c.start())
        if m:
            return m
        pos = c.end()
    return pattern.search(text, pos)


def inject(html: str, tag: str = CLIENT_TAG) -> str:
    bom = ""
    if html.startswith("﻿"):
        bom, html = "﻿", html[1:]
    m = _find(_HEAD, html)
    if m:
        return bom + html[:m.end()] + tag + html[m.end():]
    m = _find(_HTML, html)
    if m:
        return bom + html[:m.end()] + "<head>" + tag + "</head>" + html[m.end():]
    return bom + SKELETON + tag + html
