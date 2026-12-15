"""Native Office Math (OMML) for formula spans inside slide text.

Sources write formulas as linear text ("sigma_eff / sigma_1 <= 1 + 3 phi ...").
This module recognises a self-contained formula span inside such a sentence and
converts it to native Office Math (OMML) so PowerPoint shows an editable equation
instead of a plain string. Conversion is conservative:

  * a span is converted only when a relation operator is present and every token
    after trimming surrounding prose is a recognised math token;
  * anything else returns None and the caller keeps the original text unchanged;
  * numbers, identifiers and nesting are preserved: the linearisation of the
    produced OMML carries the same numeric sequence as the source span, and that
    invariant is asserted before the span is accepted.

The output elements are meant to be inserted inside an existing DrawingML
paragraph (`<a:p>`): inline math is `<a14:m><m:oMath>...</m:oMath></a14:m>`, display
math is `<a14:m><m:oMathPara><m:oMath>...</m:oMath></m:oMathPara></a14:m>`.
"""
from __future__ import annotations

import re

from lxml import etree

A14_NS = "http://schemas.microsoft.com/office/drawing/2010/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"

A14 = "{%s}" % A14_NS
M = "{%s}" % M_NS
A = "{%s}" % A_NS

REL_OPS = ("<=", ">=", "!=", "==", "->", "=>", "=", "<", ">", "\u2264", "\u2265", "\u2260", "\u2248", "\u2192", "\u21d2")
REL_DISPLAY = {"<=": "\u2264", ">=": "\u2265", "!=": "\u2260", "==": "=", "->": "\u2192", "=>": "\u21d2",
               "*": "\u00b7", "-": "\u2212", ".": "\u00b7"}
ADD_OPS = ("+", "-", "\u2212", "\u00b1")
MUL_OPS = ("*", "\u00b7", "\u00d7", ".")
DIV_OPS = ("/",)

# multi-letter identifiers that are genuine math words, not prose
MATH_WORDS = {
    "min", "max", "grad", "div", "curl", "exp", "log", "ln", "sin", "cos", "tan", "sqrt", "sum", "lim",
    "det", "tr", "sup", "inf", "const", "diag", "rank", "sgn", "sign", "arg", "mod", "var", "cov",
    "mean", "std", "Re", "Im",
}
GREEK_NAMES = {
    "alpha", "beta", "gamma", "delta", "epsilon", "varepsilon", "zeta", "eta", "theta", "vartheta",
    "iota", "kappa", "lambda", "mu", "nu", "xi", "pi", "rho", "sigma", "tau", "upsilon", "phi",
    "varphi", "chi", "psi", "omega", "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma",
    "Phi", "Psi", "Omega",
}
FUNCTION_WORDS = {"min", "max", "grad", "div", "curl", "exp", "log", "ln", "sin", "cos", "tan", "sqrt",
                  "sum", "lim", "det", "tr", "const", "diag", "rank", "sgn", "sign", "arg", "mod", "var",
                  "cov", "mean", "std"}

# characters allowed inside a candidate formula run (space included so words stay in one run)
_FORMULA_CHARS = "A-Za-z0-9_^+\\-*/=<>()\\[\\]{}. \u00b7\u00d7\u2212\u00b1\u2264\u2265\u2260\u2248\u2192\u21d2%\u0370-\u03ff"
FORMULA_RUN_RE = re.compile("[%s]+" % _FORMULA_CHARS)
_REL_RE = re.compile(r"<=|>=|!=|==|->|=>|[=<>]|\u2264|\u2265|\u2260|\u2248|\u2192|\u21d2")
NUM_RE_STR = r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"


class FormulaSyntaxError(ValueError):
    pass


# ------------------------------------------------------------------ tokenizer
_TOKEN_RE = re.compile(
    r"(?P<ws>\s+)"
    r"|(?P<num>%s)"
    r"|(?P<ident>[A-Za-z\u0370-\u03ff][A-Za-z0-9]*)"
    r"|(?P<op><=|>=|!=|==|->|=>|[=<>+\-\u2212\u00b1*/\u00b7\u00d7.\u2264\u2265\u2260\u2248\u2192\u21d2^_()\[\]{}%%])"
    % NUM_RE_STR
)


def _scan(text):
    """Tokens with (kind, value, start, end); raises on an unrecognised character."""
    out = []
    pos = 0
    while pos < len(text):
        m = _TOKEN_RE.match(text, pos)
        if not m:
            raise FormulaSyntaxError("unrecognised character %r at %d" % (text[pos], pos))
        pos = m.end()
        if m.lastgroup == "ws":
            continue
        kind = m.lastgroup
        out.append((kind, m.group(0), m.start(), m.end()))
    return out


def _is_math_ident(word, prev_char=""):
    if not word:
        return False
    if len(word) == 1:
        return True
    if re.match(r"^[A-Za-z]\d{1,2}$", word):
        return True
    if word in MATH_WORDS or word in GREEK_NAMES:
        return True
    if prev_char in ("_", "^") and len(word) <= 6 and word.isalpha():
        return True
    return False


# ------------------------------------------------------------------ span finder
def _trim_run(run):
    """Cut prose from a candidate run until only math tokens remain, or None.

    Leading/trailing prose is cut; if an interior prose token remains, everything
    after the last prose token is cut, then trailing prose is cut again. Loops
    until the candidate edge tokens are math tokens or nothing is left.
    """
    lo, hi = 0, len(run)
    for _ in range(64):
        try:
            toks = _scan(run[lo:hi])
        except FormulaSyntaxError:
            return None
        if not toks:
            return None
        flags = []
        for i, (kind, val, s, e) in enumerate(toks):
            if kind == "ident":
                prev = run[lo + s - 1] if lo + s > 0 else ""
                flags.append(not _is_math_ident(val, prev))
            else:
                flags.append(False)
        if not any(flags):
            return lo, hi
        if flags[0]:
            lo = lo + toks[0][3]
            continue
        if flags[-1]:
            hi = lo + toks[-1][2]
            continue
        last_prose = max(i for i, f in enumerate(flags) if f)
        hi = lo + toks[last_prose][3]
    return None


def find_formula_spans(text):
    """Non-overlapping formula spans inside text: [{'start','end','text'}]."""
    text = text or ""
    spans = []
    for m in FORMULA_RUN_RE.finditer(text):
        run = m.group(0)
        if not _REL_RE.search(run):
            continue
        trimmed = _trim_run(run)
        if not trimmed:
            continue
        s, e = trimmed
        raw = run[s:e]
        core = raw.strip()
        core = core.rstrip(".,;:").strip()
        core = core.lstrip(".,;:").strip()
        if not core or len(core) < 3:
            continue
        # after trimming, the core itself must still state a relation and carry a symbol/number:
        # fragments such as "[.]" left over from "where [.] denotes ..." are not formulas
        if not _REL_RE.search(core) or not re.search(r"[A-Za-z0-9]", core):
            continue
        # a span may not begin or end with a relation/operator (e.g. "<j> = ..." is notation prose)
        if core[0] in "<>=+-\u2212*/\u2264\u2265\u2248\u2192" or core[-1] in "<>=+-\u2212*/\u2264\u2265\u2248\u2192":
            continue
        try:
            ast = parse(core)
            xml = to_omml_xml(ast)
            lin = linearize_omml(etree.fromstring(xml))
        except Exception:
            continue
        if _digits(core) != _digits(lin):
            continue
        start = m.start() + s + raw.find(core)
        end = start + len(core)
        spans.append({"start": start, "end": end, "text": text[start:end]})
    return spans


def _digits(text):
    return re.findall(NUM_RE_STR, text or "")


# ------------------------------------------------------------------ parser
# AST nodes are tuples:
#   ("run", text, upright)
#   ("row", [nodes])
#   ("frac", num_nodes, den_nodes)
#   ("sub", base_nodes, sub_nodes)
#   ("sup", base_nodes, sup_nodes)
#   ("subsup", base_nodes, sub_nodes, sup_nodes)
#   ("delim", beg, end, inner_nodes)


class _Parser:
    def __init__(self, tokens, source):
        self.toks = tokens
        self.i = 0
        self.src = source

    def peek(self):
        if self.i < len(self.toks):
            t = self.toks[self.i]
            return t[0], t[1]
        return None, None

    def take(self):
        tok = (self.peek()[0], self.peek()[1])
        self.i += 1
        return tok

    def expect_op(self, op):
        kind, val = self.take()
        if kind != "op" or val != op:
            raise FormulaSyntaxError("expected %r, got %r" % (op, val))

    def parse(self):
        nodes = self.relation()
        if self.i != len(self.toks):
            raise FormulaSyntaxError("unexpected token %r" % (self.peek()[1],))
        return nodes

    def relation(self):
        nodes = self.additive()
        while True:
            kind, val = self.peek()
            if kind == "op" and val in REL_OPS:
                self.take()
                right = self.additive()
                nodes = nodes + [("run", " %s " % REL_DISPLAY.get(val, val), False)] + right
            else:
                break
        return nodes

    def additive(self):
        nodes = []
        kind, val = self.peek()
        if kind == "op" and val in ("+", "-", "\u2212"):
            self.take()
            nodes.append(("run", "\u2212" if val in ("-", "\u2212") else val, False))
        first = self.multiplicative()
        nodes.extend(first)
        while True:
            kind, val = self.peek()
            if kind == "op" and val in ("+", "-", "\u2212", "\u00b1"):
                self.take()
                sym = "-" if val == "\u2212" else val
                display = {"+": " + ", "-": " \u2212 ", "\u00b1": " \u00b1 "}[sym]
                nodes.append(("run", display, False))
                nodes.extend(self.multiplicative())
            else:
                break
        return nodes

    def multiplicative(self):
        nodes = []
        pending_space = False
        while True:
            kind, val = self.peek()
            if kind == "op" and val == "/":
                self.take()
                right = self.factor()
                if not nodes:
                    raise FormulaSyntaxError("division without numerator")
                left = self._take_last_operand(nodes)
                nodes.append(("frac", left, right))
                pending_space = False
                continue
            if kind is None or (kind == "op" and (val in REL_OPS or val in ("+", "-", "\u2212", "\u00b1", ")", "]", "}", ","))):
                break
            if kind == "op" and val in ("*", "\u00b7", "\u00d7", "."):
                self.take()
                while nodes and nodes[-1] == ("run", " ", False):
                    nodes.pop()
                nodes.append(("run", " \u00b7 ", False))
                pending_space = False
                continue
            if (pending_space or nodes) and not (nodes and nodes[-1][0] == "run" and nodes[-1][1].endswith(" ")):
                nodes.append(("run", " ", False))
            factor = self.factor()
            nodes.extend(factor)
            pending_space = False
        # collapse doubled space runs
        return [n for i, n in enumerate(nodes) if not (n == ("run", " ", False) and i > 0 and nodes[i - 1] == ("run", " ", False))]

    def _take_last_operand(self, nodes):
        """Pop the last factor (with its decoration) from nodes as the numerator."""
        # drop trailing space
        while nodes and nodes[-1] == ("run", " ", False):
            nodes.pop()
        if not nodes:
            raise FormulaSyntaxError("empty numerator")
        # a factor may be a nested sub/sup/subsup with base inside; it is always one node here
        last = nodes.pop()
        # if the last node is a plain closing delimiter group (delim node) or atom run, it is the operand
        if last[0] not in ("run", "delim", "frac", "sub", "sup", "subsup", "row"):
            raise FormulaSyntaxError("bad numerator")
        if last[0] == "run" and last[1].strip() == "":
            raise FormulaSyntaxError("empty numerator")
        return [last]

    def factor(self):
        kind, val = self.peek()
        if kind == "op" and val == "(":
            self.take()
            inner = self.relation()
            self.expect_op(")")
            base = [("delim", "(", ")", inner)]
        elif kind == "op" and val == "[":
            self.take()
            inner = self.relation()
            self.expect_op("]")
            base = [("delim", "[", "]", inner)]
        elif kind == "op" and val == "{":
            self.take()
            inner = self.relation()
            self.expect_op("}")
            base = [("delim", "{", "}", inner)]
        elif kind == "num":
            self.take()
            base = [("run", val, True)]
        elif kind == "ident":
            self.take()
            prev = ""
            base = [("run", val, val in MATH_WORDS)]
        else:
            raise FormulaSyntaxError("expected operand, got %r" % (val,))
        # decorations _ and ^ in either order
        sub = sup = None
        for _ in range(2):
            kind, val = self.peek()
            if kind == "op" and val == "_" and sub is None:
                self.take()
                sub = self._script_operand()
            elif kind == "op" and val == "^" and sup is None:
                self.take()
                sup = self._script_operand()
            else:
                break
        if sub is not None and sup is not None:
            return [("subsup", base, sub, sup)]
        if sub is not None:
            return [("sub", base, sub)]
        if sup is not None:
            return [("sup", base, sup)]
        return base

    def _script_operand(self):
        kind, val = self.peek()
        if kind == "op" and val == "{":
            self.take()
            inner = self.relation()
            self.expect_op("}")
            return inner
        if kind == "op" and val == "(":
            self.take()
            inner = self.relation()
            self.expect_op(")")
            return [("delim", "(", ")", inner)]
        if kind == "num":
            self.take()
            return [("run", val, True)]
        if kind == "ident":
            self.take()
            if len(val) > 8:
                raise FormulaSyntaxError("script too long")
            return [("run", val, False)]
        if kind == "op" and val in ("+", "-", "\u2212"):
            self.take()
            return [("run", "\u2212" if val in ("-", "\u2212") else "+", False)] + self._script_operand()
        raise FormulaSyntaxError("bad script operand %r" % (val,))


def parse(text):
    text = (text or "").strip()
    if not text:
        raise FormulaSyntaxError("empty formula")
    tokens = _scan(text)
    if not tokens:
        raise FormulaSyntaxError("empty formula")
    return _Parser(tokens, text).parse()


# ------------------------------------------------------------------ OMML output
def _esc(text):
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _seq_xml(nodes):
    return "".join(_node_xml(n) for n in nodes)


def _node_xml(node):
    kind = node[0]
    if kind == "run":
        text, upright = node[1], node[2]
        rpr = '<m:rPr><m:sty m:val="p"/></m:rPr>' if upright else ""
        return '<m:r>%s<m:t xml:space="preserve">%s</m:t></m:r>' % (rpr, _esc(text))
    if kind == "row":
        return _seq_xml(node[1])
    if kind == "frac":
        return "<m:f><m:num>%s</m:num><m:den>%s</m:den></m:f>" % (_seq_xml(node[1]), _seq_xml(node[2]))
    if kind == "sub":
        return "<m:sSub><m:e>%s</m:e><m:sub>%s</m:sub></m:sSub>" % (_seq_xml(node[1]), _seq_xml(node[2]))
    if kind == "sup":
        return "<m:sSup><m:e>%s</m:e><m:sup>%s</m:sup></m:sSup>" % (_seq_xml(node[1]), _seq_xml(node[2]))
    if kind == "subsup":
        return ("<m:sSubSup><m:e>%s</m:e><m:sub>%s</m:sub><m:sup>%s</m:sup></m:sSubSup>"
                % (_seq_xml(node[1]), _seq_xml(node[2]), _seq_xml(node[3])))
    if kind == "delim":
        beg, end, inner = node[1], node[2], node[3]
        return ('<m:d><m:dPr><m:begChr m:val="%s"/><m:endChr m:val="%s"/></m:dPr><m:e>%s</m:e></m:d>'
                % (_esc(beg), _esc(end), _seq_xml(inner)))
    raise FormulaSyntaxError("unknown node %r" % (kind,))


def to_omml_xml(ast):
    return '<m:oMath xmlns:m="%s">%s</m:oMath>' % (M_NS, _seq_xml(ast))


def formula_to_omml(text, display=False):
    """OMML element (`a14:m`) for a formula span, or None when not safely convertible."""
    text = (text or "").strip()
    if not _REL_RE.search(text) or not re.search(r"[A-Za-z0-9]", text):
        return None
    if text[0] in "<>=+-\u2212*/\u2264\u2265\u2248\u2192" or text[-1] in "<>=+-\u2212*/\u2264\u2265\u2248\u2192":
        return None
    try:
        for kind, val, s, e in _scan(text):
            if kind == "ident":
                prev = text[s - 1] if s > 0 else ""
                if not _is_math_ident(val, prev):
                    return None
        ast = parse(text)
        math_el = etree.fromstring(to_omml_xml(ast))
        lin = linearize_omml(math_el)
    except Exception:
        return None
    if _digits(text) != _digits(lin):
        return None
    wrapper = etree.Element(A14 + "m", nsmap={"a14": A14_NS, "m": M_NS})
    if display:
        para = etree.SubElement(wrapper, M + "oMathPara", nsmap={"m": M_NS})
        para.append(math_el)
    else:
        wrapper.append(math_el)
    return wrapper


# ------------------------------------------------------------------ linearisation
def _local(tag):
    return tag.split("}")[-1] if isinstance(tag, str) else ""


def linearize_omml(el):
    """Plain-text linearisation of an OMML (or a14:m) element, for inspection and checks."""
    tag = _local(el.tag)
    if tag == "r":
        return "".join(t.text or "" for t in el.findall("%st" % M))
    if tag == "f":
        num = el.find("%snum" % M)
        den = el.find("%sden" % M)
        n = linearize_omml(num) if num is not None else ""
        d = linearize_omml(den) if den is not None else ""
        if re.search(r"[+\-\u2212]", n) and not (n.startswith("(") and n.endswith(")")):
            n = "(" + n + ")"
        if (re.search(r"[+\-\u2212 ]", d) or "/" in d) and not (d.startswith("(") and d.endswith(")")):
            d = "(" + d + ")"
        return n + "/" + d
    if tag == "sSub":
        return linearize_omml(el.find("%se" % M)) + "_" + linearize_omml(el.find("%ssub" % M))
    if tag == "sSup":
        return linearize_omml(el.find("%se" % M)) + "^" + linearize_omml(el.find("%ssup" % M))
    if tag == "sSubSup":
        return (linearize_omml(el.find("%se" % M)) + "_" + linearize_omml(el.find("%ssub" % M))
                + "^" + linearize_omml(el.find("%ssup" % M)))
    if tag == "d":
        beg, end = "(", ")"
        dpr = el.find("%sdPr" % M)
        if dpr is not None:
            b = dpr.find("%sbegChr" % M)
            e = dpr.find("%sendChr" % M)
            if b is not None and b.get("%sval" % M):
                beg = b.get("%sval" % M)
            if e is not None and e.get("%sval" % M):
                end = e.get("%sval" % M)
        inner = "".join(linearize_omml(c) for c in el.findall("%se" % M))
        return beg + inner + end
    # oMath, oMathPara, e, num, den, sub, sup, a14:m and anything structural
    return "".join(linearize_omml(c) for c in el)


def paragraph_text_with_math(p_el):
    """Text of an `<a:p>` element, including any inline OMML math in reading order."""
    out = []
    for child in p_el:
        tag = _local(child.tag)
        if tag == "r":
            out.append("".join(t.text or "" for t in child.findall("%st" % A)))
        elif tag == "fld":
            out.append("".join(t.text or "" for t in child.findall("%st" % A)))
        elif tag == "br":
            out.append("\n")
        elif child.tag == A14 + "m" or tag == "m":
            out.append(linearize_omml(child))
    return "".join(out)


def count_math_paragraphs(element):
    """Number of a14:m equation objects under an XML element."""
    return len(element.findall(".//%sm" % A14))


def remove_math(element):
    """Remove a14:m equation elements from an XML element (used when text is cleared)."""
    n = 0
    for el in list(element.iter(A14 + "m")):
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)
            n += 1
    return n
