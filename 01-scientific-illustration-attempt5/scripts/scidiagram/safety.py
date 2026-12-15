"""Active-content and external-reference checks for SVG input.

The tool accepts SVG files it did not write, and an SVG can carry scripts,
event handlers, remote images or entity declarations.  Those are not needed to
draw a scientific figure, so they are detected and refused before anything is
handed to a browser or a parser that would resolve them.
"""

from __future__ import annotations

import re

ACTIVE_PATTERNS = [
    ("script", re.compile(r"<\s*script[\s>]", re.I)),
    ("event-handler", re.compile(r"\son[a-zA-Z]+\s*=", re.I)),
    ("javascript-url", re.compile(r"javascript\s*:", re.I)),
    ("foreign-object", re.compile(r"<\s*foreignObject[\s>]", re.I)),
    ("doctype-entity", re.compile(r"<!\s*(DOCTYPE|ENTITY)", re.I)),
    ("processing-instruction", re.compile(r"<\?\s*(?!xml)", re.I)),
]

EXTERNAL_PATTERNS = [
    ("remote-image", re.compile(r"<(image|use|feImage)[^>]*(xlink:)?href\s*=\s*\"\s*(https?:)?//", re.I)),
    ("local-file-ref", re.compile(r"(xlink:)?href\s*=\s*\"\s*file:", re.I)),
    ("remote-css", re.compile(r"@import\s+url\(", re.I)),
    ("remote-font", re.compile(r"url\(\s*['\"]?(https?:)?//", re.I)),
]


def scan(svg_text):
    """Return the active and external features found in an SVG document."""
    text = svg_text or ""
    active, external = [], []
    for name, pattern in ACTIVE_PATTERNS:
        m = pattern.search(text)
        if m:
            active.append({"feature": name, "sample": text[max(0, m.start() - 20):m.end() + 40][:120]})
    for name, pattern in EXTERNAL_PATTERNS:
        m = pattern.search(text)
        if m:
            external.append({"feature": name, "sample": text[max(0, m.start() - 20):m.end() + 40][:120]})
    reasons = []
    if active:
        reasons.append("the document contains active content (%s)"
                       % ", ".join(a["feature"] for a in active))
    if external:
        reasons.append("the document references external resources (%s)"
                       % ", ".join(a["feature"] for a in external))
    return {
        "active": active,
        "external": external,
        "safe_to_open_in_browser": not active and not external,
        "safe_to_parse": not any(a["feature"] == "doctype-entity" for a in active),
        "reasons": reasons,
    }


def sanitize_for_preview(svg_text):
    """Remove active content from a copy used only for raster previews."""
    out = re.sub(r"<\s*script[^>]*>.*?<\s*/\s*script\s*>", "", svg_text or "",
                 flags=re.I | re.S)
    out = re.sub(r"<\s*script[^>]*/>", "", out, flags=re.I)
    out = re.sub(r"<\s*foreignObject[^>]*>.*?<\s*/\s*foreignObject\s*>", "", out, flags=re.I | re.S)
    out = re.sub(r"\son[a-zA-Z]+\s*=\s*(\"[^\"]*\"|'[^']*')", "", out)
    out = re.sub(r"javascript\s*:", "", out, flags=re.I)
    return out


def browser_flags():
    """Arguments that keep a headless browser away from the network.

    ``--blink-settings=scriptEnabled=false`` was tried and rejected: with it
    Chrome exits 0 and writes no screenshot, so the render would silently fall
    back.  Script safety therefore comes from refusing documents that carry
    script before they reach the browser, and the resolver is blocked here.
    """
    return ["--host-resolver-rules=MAP * ~NOTFOUND", "--disable-plugins",
            "--no-default-browser-check", "--disable-remote-fonts"]


def xml_parser(huge_tree=False):
    """An lxml parser that never expands entities or fetches external DTDs."""
    from lxml import etree

    return etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False,
                           huge_tree=huge_tree, recover=False)


def etree_parse(text):
    """Parse SVG text with the hardened parser (entities stay unexpanded)."""
    from lxml import etree

    return etree.fromstring((text or "").encode("utf-8"), parser=xml_parser())


def etree_tostring(root, pretty=True):
    """Serialise an lxml tree back to UTF-8 text."""
    from lxml import etree

    return etree.tostring(root, xml_declaration=True, encoding="UTF-8",
                          pretty_print=pretty).decode("utf-8")
