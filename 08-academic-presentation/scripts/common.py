"""ScholarNarrative / EACP common layer.

Deterministic helpers shared by every module. No network access, no model calls.
All paths are resolved relative to the caller-supplied roots so the same code runs
on Windows and on the Linux evaluation image.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

# ----------------------------------------------------------------------------
# JSON / IO
# ----------------------------------------------------------------------------

def load_json(path: str | os.PathLike, default: Any = None) -> Any:
    p = Path(path)
    if not p.is_file():
        return default
    # utf-8-sig: input files are often written on Windows with a byte-order mark
    with p.open("r", encoding="utf-8-sig") as fh:
        return json.load(fh)


def save_json(path: str | os.PathLike, obj: Any) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    tmp.replace(p)
    return p


def save_text(path: str | os.PathLike, text: str) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")
    return p


def sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().upper()


def rel_or_abs(path: Path, base: Path) -> str:
    """Prefer a POSIX relative reference; fall back to the absolute string."""
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except (ValueError, OSError):
        return str(path)


# ----------------------------------------------------------------------------
# Run log
# ----------------------------------------------------------------------------

class RunLog:
    """Append-only, timestamped execution log.

    Timestamps are captured from the system clock at write time. This is the
    defect that Stage 0 review found in the hand-written log, so it is fixed
    structurally here: the logger, not the author, stamps every line.
    """

    def __init__(self, path: str | os.PathLike, header: str = ""):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if header:
            self._write(header.rstrip("\n"))
        self.t0 = time.time()

    def _write(self, line: str) -> None:
        with self.path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")

    def section(self, title: str) -> None:
        self._write("")
        self._write("=" * 78)
        self._write(f"[{self.stamp()}] {title}")
        self._write("=" * 78)

    def info(self, msg: str) -> None:
        self._write(f"[{self.stamp()}] {msg}")

    def kv(self, key: str, value: Any) -> None:
        self._write(f"[{self.stamp()}]   {key:<28} {value}")

    def warn(self, msg: str) -> None:
        self._write(f"[{self.stamp()}] WARN  {msg}")

    def error(self, msg: str) -> None:
        self._write(f"[{self.stamp()}] ERROR {msg}")

    def stamp(self) -> str:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())

    def elapsed(self) -> float:
        return round(time.time() - self.t0, 1)


# ----------------------------------------------------------------------------
# Text utilities
# ----------------------------------------------------------------------------

_WS = re.compile(r"[ \t\u00a0]+")
_HYPHEN_BREAK = re.compile(r"(\w)-\n(\w)")


def normalise_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _HYPHEN_BREAK.sub(r"\1\2", text)
    text = _WS.sub(" ", text)
    return text.strip()


def split_sentences(text: str) -> list[str]:
    """Sentence split that keeps decimals and common abbreviations intact."""
    text = normalise_text(text)
    if not text:
        return []
    protected = text
    for abbr in ("e.g.", "i.e.", "et al.", "Fig.", "Figs.", "Tab.", "vs.", "approx.", "ca."):
        protected = protected.replace(abbr, abbr.replace(".", "\u2024"))
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9(\[])", protected)
    out = []
    for p in parts:
        p = p.replace("\u2024", ".").strip()
        if p:
            out.append(p)
    return out


UNIT_WHITELIST = [
    "%", "wt%", "at%", "vol%", "mg", "g", "kg", "ug", "\u00b5g", "ng", "mL", "ml", "L", "\u00b5L", "uL",
    "h", "min", "s", "ms", "d", "day", "days", "yr", "years",
    "\u00b0C", "K", "nm", "\u00b5m", "um", "mm", "cm", "m", "km",
    "mM", "\u00b5M", "uM", "nM", "M", "mol", "mmol", "\u00b5mol", "umol",
    "eV", "keV", "MeV", "kV", "V", "mV", "\u00b5V", "uV",
    "mA", "\u00b5A", "uA", "A", "W", "mW", "kW", "mW/cm2",
    "S", "mS", "\u00b5S", "uS", "S/cm", "\u03a9", "ohm", "k\u03a9", "M\u03a9",
    "F", "mF", "\u00b5F", "uF", "nF", "pF",
    "J", "kJ", "mJ", "N", "mN", "\u00c5",
    "Gy", "kDa", "Da", "ppm", "ppb", "x", "\u00d7", "rpm", "psi", "bar", "Pa", "MPa", "GPa", "Hz", "kHz", "MHz",
]

_UNIT_ALT = "|".join(sorted((re.escape(u) for u in UNIT_WHITELIST), key=len, reverse=True))
NUMBER_RE = re.compile(
    rf"(?<![\w.])(-?\d+(?:\.\d+)?)\s*({_UNIT_ALT})(?![\w])"
)
BARE_NUMBER_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)(?![\w])")
RANGE_RE = re.compile(
    rf"(?<![\w.])(-?\d+(?:\.\d+)?)\s*(?:-|\u2013|\bto\b|\band\b)\s*(-?\d+(?:\.\d+)?)\s*"
    rf"({_UNIT_ALT})(?![\w])")
# "0.82, 0.86, 0.84 and 0.78 V" / "0.82、0.86、0.84 和 0.78 V" list one unit after several
# numbers; each member is still a quantity with that unit.
LIST_RE = re.compile(
    rf"(?<![\w.\-])((?:\d+(?:\.\d+)?\s*(?:,|\uff0c|\u3001|;|\uff1b|\u548c|and|&)\s*)+\d+(?:\.\d+)?)\s*"
    rf"({_UNIT_ALT})(?![\w])")


@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str
    raw: str
    start: int
    end: int

    def key(self) -> tuple[float, str]:
        return (round(self.value, 6), self.unit)


def extract_quantities(text: str) -> list[Quantity]:
    out = []
    seen: set[tuple[float, str]] = set()
    for m in NUMBER_RE.finditer(text):
        try:
            val = float(m.group(1))
        except ValueError:
            continue
        unit = m.group(2)
        raw = m.group(0).strip()
        # "16S rRNA" is a ribosomal subunit, not sixteen siemens: a letter glued straight
        # onto the digits is an identifier unless a space separates it.
        if unit == "S" and raw == f"{m.group(1)}S":
            continue
        out.append(Quantity(val, unit, raw, m.start(), m.end()))
        seen.add((round(val, 6), unit))
    # "300 and 800 K" / "5 to 25 at%" state the unit once; the leading number still
    # carries it, and a claim that repeats the lower bound must stay traceable.
    for m in RANGE_RE.finditer(text):
        unit = m.group(3)
        for raw in (m.group(1), m.group(2)):
            try:
                val = float(raw)
            except ValueError:
                continue
            if (round(val, 6), unit) not in seen:
                out.append(Quantity(val, unit, m.group(0).strip(), m.start(), m.end()))
                seen.add((round(val, 6), unit))
    for m in LIST_RE.finditer(text):
        unit = m.group(2)
        for num in re.findall(r"\d+(?:\.\d+)?", m.group(1)):
            val = float(num)
            if (round(val, 6), unit) not in seen:
                out.append(Quantity(val, unit, m.group(0).strip(), m.start(), m.end()))
                seen.add((round(val, 6), unit))
    return out


def quantities_in(text: str) -> set[tuple[float, str]]:
    return {q.key() for q in extract_quantities(text)}


# Unitless statistics carry no unit, so the quantity extractor cannot see them. They are
# captured separately because "r = 0.42" is exactly as checkable as "42 mV".
# The comparison operator is captured too: "p < 0.05" and "p > 0.05" carry the same two
# tokens without it, and reversing it reverses the claim.
STAT_RE = re.compile(
    # (?<![\w-]) keeps identifiers such as "Fe-N4" or "IL-6" out: they are names, not
    # "n = 4" or "n = 6". The trailing (?![\w]) does the same for values like "N4p".
    r"(?<![\w-])(r|R2|R\u00b2|R\^2|p|n|beta|\u03b2|AUC|MAE|RMSE|kappa|\u03ba)\s*"
    r"(<=|>=|\u2264|\u2265|<|>|=|~|\u2248|\u223c|\bis\b)?\s*(-?\d+(?:\.\d+)?)(?![\w])",
    re.I)

_OP_NORMAL = {"\u2264": "<=", "\u2265": ">=", "\u2248": "=", "\u223c": "=", "~": "=", None: "=", "is": "="}


def _norm_op(op: str | None) -> str:
    if op is None:
        return "="
    op = op.strip().lower()
    return _OP_NORMAL.get(op, _OP_NORMAL.get(op[0] if op else None, op))


def _norm_stat_key(key: str) -> str:
    k = key.lower().replace("^", "").replace("\u00b2", "2")
    return {"\u03b2": "beta", "\u03ba": "kappa"}.get(k, k)


def stat_tokens(text: str) -> set[tuple[str, float]]:
    """Extract (name, value) pairs for common reported statistics (operator ignored)."""
    out = set()
    for k, _op, v in STAT_RE.findall(text):
        try:
            out.add((_norm_stat_key(k), round(float(v), 6)))
        except ValueError:
            continue
    return out


def stat_ops(text: str) -> set[tuple[str, str, float]]:
    """Extract (name, operator, value); operator is one of <, <=, >, >=, =."""
    out = set()
    for k, op, v in STAT_RE.findall(text):
        try:
            out.add((_norm_stat_key(k), _norm_op(op), round(float(v), 6)))
        except ValueError:
            continue
    return out


# ----------------------------------------------------------------------------
# Direction of an effect (lexical, explicitly heuristic)
# ----------------------------------------------------------------------------

DIRECTION_UP = re.compile(
    r"\b(increas\w+|ris(?:e|es|en|ing)|rose|higher|elevat\w+|gained|gains|enhanc\w+|"
    r"improv\w+|greater|larger|up-?regulat\w+|rais(?:e|es|ed)|grow(?:s|n|ing)?|grew|"
    r"surge[ds]?|exacerbat\w+|worsen\w*)\b", re.I)
DIRECTION_DOWN = re.compile(
    r"\b(decreas\w+|reduc\w+|reduction|declin\w+|lower(?:ed|s)?|fall(?:s|ing)?|fell|fallen|"
    r"drop(?:s|ped)?|diminis\w+|impair\w*|attenuat\w+|smaller|less|shrink\w*|shrank|"
    r"down-?regulat\w+|suppress\w+|deplet\w+|diminish\w*)\b", re.I)
NEGATION_RE = re.compile(
    r"\b(no|not|without|none|never|neither|nor|failed to|did not|does not|do not|"
    r"no significant|not significant)\b", re.I)

FROM_TO_RE = re.compile(
    r"\bfrom\s+(-?\d+(?:\.\d+)?)\s*([^\s,;.]*)\s+to\s+(-?\d+(?:\.\d+)?)", re.I)


def direction_words(text: str) -> tuple[int, int]:
    """(up_count, down_count) from directional lexemes."""
    return len(DIRECTION_UP.findall(text)), len(DIRECTION_DOWN.findall(text))


def from_to_sign(text: str) -> str | None:
    """'up' when a single 'from A ... to B' pair rises, 'down' when it falls, else None."""
    pairs = FROM_TO_RE.findall(text)
    if len(pairs) != 1:
        return None
    try:
        a, b = float(pairs[0][0]), float(pairs[0][2])
    except ValueError:
        return None
    if b > a:
        return "up"
    if b < a:
        return "down"
    return None


def direction_sign(text: str) -> str | None:
    """Net direction of a sentence; None when absent or mixed."""
    up, down = direction_words(text)
    if up and not down:
        return "up"
    if down and not up:
        return "down"
    return None


def sentences_with(text: str, needle_value: float, needle_unit: str | None = None) -> list[str]:
    """Sentences that contain the given numeric value (and unit, when given)."""
    out = []
    for s in split_sentences(text):
        for q in extract_quantities(s):
            if abs(q.value - needle_value) < 1e-9 and (needle_unit is None or q.unit == needle_unit):
                out.append(s)
                break
    return out


# ----------------------------------------------------------------------------
# Locators
# ----------------------------------------------------------------------------

LOCATOR_PATTERNS = {
    "figure": re.compile(r"\b(?:Fig(?:ure)?\.?)\s*(\d+[a-z]?)", re.I),
    "table": re.compile(r"\b(?:Tab(?:le)?\.?)\s*(\d+[a-z]?)", re.I),
    "section": re.compile(r"\b(?:Section|Sec\.)\s*(\d+(?:\.\d+)*)", re.I),
    "equation": re.compile(r"\b(?:Eq(?:uation)?\.?)\s*\(?(\d+[a-z]?)\)?", re.I),
}


def find_locators(text: str) -> list[dict[str, str]]:
    hits: list[dict[str, str]] = []
    for kind, rx in LOCATOR_PATTERNS.items():
        for m in rx.finditer(text):
            hits.append({"kind": kind, "label": f"{kind.capitalize()} {m.group(1)}", "token": m.group(0)})
    return hits


def make_locator(kind: str, label: str, page: int | None = None) -> str:
    base = f"{kind}:{label}"
    return f"{base}@p{page}" if page else base


# ----------------------------------------------------------------------------
# Language heuristics (deterministic, explicitly labelled as heuristics)
# ----------------------------------------------------------------------------

CAUSAL_VERBS = re.compile(
    r"\b(caus(?:e|es|ed|ing)|driv(?:e|es|en)|leads? to|led to|result(?:s|ed)? in|"
    r"induces?|induced|triggers?|triggered|promotes?|promoted|inhibit(?:s|ed)?|"
    r"attributable to|due to|because of|gives? rise to|"
    r"reduc(?:e|es|ed|ing)|lower(?:s|ed|ing)|increas(?:e|es|ed|ing)|rais(?:e|es|ed)|"
    r"improv(?:e|es|ed)|decreas(?:e|es|ed)|enhanc(?:e|es|ed)|prevent(?:s|ed|ing)?|"
    r"protect(?:s|ed)?|mitigat(?:e|es|ed)|suppress(?:es|ed)?|accelerat(?:e|es|ed)|"
    r"diminish(?:es|ed)?|drop(?:s|ped)?)\b", re.I)

EFFECT_VERBS = re.compile(
    r"\b(reduc(?:e|es|ed|ing)|lower(?:s|ed|ing)|increas(?:e|es|ed|ing)|rais(?:e|es|ed)|"
    r"improv(?:e|es|ed)|decreas(?:e|es|ed)|enhanc(?:e|es|ed)|prevent(?:s|ed|ing)?|"
    r"protect(?:s|ed)?|mitigat(?:e|es|ed)|suppress(?:es|ed)?|accelerat(?:e|es|ed)|"
    r"diminish(?:es|ed)?|drop(?:s|ped)?)\b", re.I)

CORRELATION_WORDS = re.compile(
    r"\b(correlat(?:e|es|ed|ion)|associat(?:e|ed|ion)|co-?var(?:y|ies|ied)|"
    r"accompan(?:y|ies|ied)|coincid(?:e|es|ed))\b", re.I)
HEDGE_WORDS = re.compile(
    r"\b(may|might|could|suggest(?:s|ed)?|indicat(?:e|es|ed)?|appears?|"
    r"likely|possibly|potential(?:ly)?|we hypothesi[sz]e|consistent with|"
    r"remains? (?:unclear|unknown)|cannot be ruled out)\b"
    r"|推测|可能|或许|提示|尚不|有待|不能确定|无法排除", re.I)
GENERALISERS = re.compile(
    r"\b(always|never|universally|in general|proves?|proven|establishes?)\b"
    # a bare "all"/"every"/"any" is usually ordinary English ("all measured once"),
    # so it only counts when it quantifies a study object
    r"|\b(all|every|any)\s+(?:of\s+)?(?:samples?|patients?|cases?|structures?|materials?|"
    r"datasets?|systems?|studies|measurements?|subjects?|cohorts?|compounds?|alloys?|"
    r"catalysts?|conditions?|specimens?|devices?)\b", re.I)
LIMITATION_CUES = re.compile(
    r"\b(limitation|limited|caveat|only|single|small sample|n\s*=\s*\d+|"
    r"cannot|not (?:been )?(?:tested|verified|measured)|future work|"
    r"remains? to be|further (?:study|work|validation)|preliminary|"
    r"in vitro|ex vivo|in silico)\b", re.I)
INTERVENTION_CUES = re.compile(
    r"\b(knock(?:down|out)|overexpress\w*|treated?|treatment|dose[sd]?|"
    r"administered|randomi[sz]ed|control group|sham|vehicle|ablated?|"
    r"inhibit(?:or|ed)?|blocked?)\b", re.I)


def has_causal_language(text: str) -> bool:
    return bool(CAUSAL_VERBS.search(text))


def has_correlation_language(text: str) -> bool:
    return bool(CORRELATION_WORDS.search(text))


def has_intervention_language(text: str) -> bool:
    return bool(INTERVENTION_CUES.search(text))


def hedge_count(text: str) -> int:
    return len(HEDGE_WORDS.findall(text))


def has_generaliser(text: str) -> bool:
    return bool(GENERALISERS.search(text))


def is_limitation_sentence(text: str) -> bool:
    return bool(LIMITATION_CUES.search(text))


# ----------------------------------------------------------------------------
# Capability probing (M1)
# ----------------------------------------------------------------------------

@dataclass
class Capabilities:
    python: str
    python_pptx: bool
    python_pptx_version: str | None
    pdf_text_tool: str | None          # pdftotext
    pdf_render_tool: str | None        # pdftoppm
    office_cli: str | None             # soffice / libreoffice
    powerpoint_com: bool
    fonts: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "python": self.python,
            "python_pptx": self.python_pptx,
            "python_pptx_version": self.python_pptx_version,
            "pdf_text_tool": self.pdf_text_tool,
            "pdf_render_tool": self.pdf_render_tool,
            "office_cli": self.office_cli,
            "powerpoint_com": self.powerpoint_com,
            "fonts": self.fonts,
            "notes": self.notes,
            "render_backend": self.render_backend(),
        }

    def render_backend(self) -> str:
        if self.powerpoint_com:
            return "powerpoint_com"
        if self.office_cli:
            return "libreoffice"
        return "none"

    def can_build_deck(self) -> bool:
        return self.python_pptx


def _which(name: str) -> str | None:
    return shutil.which(name)


def probe_capabilities(probe_fonts: bool = True) -> Capabilities:
    caps = Capabilities(
        python=sys.version.split()[0],
        python_pptx=False,
        python_pptx_version=None,
        pdf_text_tool=_which("pdftotext"),
        pdf_render_tool=_which("pdftoppm"),
        office_cli=_which("soffice") or _which("libreoffice"),
        powerpoint_com=False,
    )
    try:
        import pptx  # noqa: F401
        caps.python_pptx = True
        caps.python_pptx_version = getattr(pptx, "__version__", "unknown")
    except Exception:
        caps.notes.append("python-pptx not importable; deck generation unavailable")

    if os.name == "nt":
        try:
            import winreg
            winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"PowerPoint.Application").Close()
            caps.powerpoint_com = True
        except Exception:
            caps.notes.append("PowerPoint.Application COM not registered")
    if caps.pdf_text_tool is None:
        caps.notes.append("pdftotext missing; falling back to pypdf text extraction")

    if probe_fonts:
        caps.fonts = list_system_fonts()[:200]
        if not caps.fonts:
            caps.notes.append("no fonts enumerated")
    return caps


_WIN_FONT_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"


def list_system_fonts() -> list[str]:
    """Return distinct font family guesses from font files, cheap and offline.

    Scans the Windows font directory when present and the usual freedesktop font
    directories otherwise, so the same capability probe works on the Linux image.
    """
    names: set[str] = set()
    dirs: list[Path] = [_WIN_FONT_DIR]
    home = Path.home()
    dirs += [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), home / ".fonts",
             home / ".local/share/fonts"]
    for d in dirs:
        if not d.is_dir():
            continue
        for p in list(d.rglob("*.[ot]t[fc]"))[:4000]:
            names.add(p.stem.split("-")[0])
    return sorted(names)


def font_available(family: str, fonts: Iterable[str]) -> bool:
    fset = {f.lower().replace(" ", "") for f in fonts}
    key = family.lower().replace(" ", "")
    return any(key in f or f in key for f in fset if f)


# ----------------------------------------------------------------------------
# Misc
# ----------------------------------------------------------------------------

def clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


# ----------------------------------------------------------------------------
# Duration parsing (seconds / minutes / decimal minutes / Chinese units)
# ----------------------------------------------------------------------------

_TIME_TOKEN = re.compile(
    r"(\d+(?:\.\d+)?)\s*(小时|小时整|个?小时|h(?:ours?|rs?)?\b|分钟|分(?!钟)|min(?:utes?|s)?\b|"
    r"秒|sec(?:onds?)?\b|s\b)", re.I)


def parse_minutes(value: Any) -> float | None:
    """Best-effort duration in minutes from a JSON scalar or a free-text span.

    Accepts numbers (minutes), "8 min", "12 minutes", "90 s", "1.5 h", "12分钟",
    "1 小时 30 分钟", "1:30". Returns None when nothing numeric is present.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict):
        for k in ("minutes", "min", "value", "duration", "duration_min", "amount"):
            if k in value:
                got = parse_minutes(value[k])
                if got is not None:
                    return got
        return None
    text = str(value).strip()
    if not text:
        return None
    m = re.search(r"\b(\d{1,2}):(\d{2})\b", text)
    if m:
        return int(m.group(1)) + int(m.group(2)) / 60.0
    total = 0.0
    hit = False
    for num, unit in _TIME_TOKEN.findall(text):
        try:
            v = float(num)
        except ValueError:
            continue
        hit = True
        u = unit.lower()
        if u.startswith(("小时", "h", "个")) or "小时" in u:
            total += v * 60.0
        elif u.startswith(("秒", "sec", "s")):
            total += v / 60.0
        else:
            total += v
    if hit:
        return round(total, 4)
    m = re.search(r"(-?\d+(?:\.\d+)?)", text)
    if m:
        return float(m.group(1))
    return None


# ----------------------------------------------------------------------------
# Artifact validity (an existing path is not necessarily a usable artifact)
# ----------------------------------------------------------------------------

def validate_artifact(path: str | os.PathLike) -> tuple[bool, str]:
    p = Path(path)
    if not p.is_file():
        return False, "missing"
    try:
        size = p.stat().st_size
    except OSError as exc:
        return False, f"stat_failed:{exc}"
    if size == 0:
        return False, "empty"
    suffix = p.suffix.lower()
    try:
        head = p.open("rb").read(16)
    except OSError as exc:
        return False, f"unreadable:{exc}"
    if suffix in (".pptx", ".docx", ".xlsx", ".zip"):
        if not head.startswith(b"PK"):
            return False, "not_a_zip_package"
    elif suffix == ".pdf":
        if not head.startswith(b"%PDF"):
            return False, "not_a_pdf"
    elif suffix == ".png":
        if not head.startswith(b"\x89PNG"):
            return False, "not_a_png"
    elif suffix == ".json":
        try:
            with p.open("r", encoding="utf-8-sig") as fh:
                json.load(fh)
        except Exception as exc:  # noqa: BLE001
            return False, f"json_invalid:{type(exc).__name__}"
    elif suffix in (".md", ".txt", ".csv"):
        try:
            p.read_text(encoding="utf-8-sig")
        except Exception:  # noqa: BLE001
            return False, "not_utf8_text"
    return True, "ok"


def claim_text(claim: dict) -> str:
    """The prose that a claim asserts. Authored plans may use text/slide_message/title."""
    for key in ("text", "slide_message", "claim", "title", "slide_title"):
        v = claim.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def run(cmd: list[str], timeout: int = 120, cwd: str | None = None) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd,
            encoding="utf-8", errors="replace",
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError:
        return 127, "", f"not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout after {timeout}s: {cmd[0]}"
