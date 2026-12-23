"""
pdf_text.py — Make model-written text safe for the report's fonts.

The body text is IBM Plex (a Latin subset) and the charts use Helvetica
(WinAnsi). Neither has the rupee sign, the Unicode hyphen variants some models
emit instead of "-", or the narrow and figure spaces, and each would render as
an empty box. Map them to characters both fonts have.
"""
import re

_RUPEE_RE = re.compile("\u20b9\\s*")
_RUPEE_UNIT_RE = re.compile("\u20b9\\s*(?=\\))")      # "Diluted EPS (\u20b9)": no space before the bracket

_SUBSTITUTES = str.maketrans({
    "\u2010": "-",    # hyphen
    "\u2011": "-",    # non-breaking hyphen (gpt-oss writes "Q2\u2011FY26")
    "\u2012": "-",    # figure dash
    "\u2212": "-",    # minus sign (Plex has it, Helvetica does not)
    "\u2007": " ",    # figure space
    "\u2009": " ",    # thin space (missing from Plex Mono)
    "\u202f": " ",    # narrow no-break space
    "\u2248": "~",    # almost equal to
    "\u2192": "->",   # rightwards arrow
    "\u2264": "<=",
    "\u2265": ">=",
})


def pdf_safe(s: str) -> str:
    """Return ``s`` with every character the PDF fonts lack replaced."""
    return _RUPEE_RE.sub("Rs. ", _RUPEE_UNIT_RE.sub("Rs.", s)).translate(_SUBSTITUTES)
