"""Tests for pdf_text.pdf_safe: characters the report's fonts cannot draw."""
from pdf_text import pdf_safe


def test_maps_characters_the_fonts_lack():
    raw = ("\N{INDIAN RUPEE SIGN} 215.29 bn, Q2\N{NON-BREAKING HYPHEN}FY26 "
           "top\N{HYPHEN}line, \N{MINUS SIGN}3\N{NARROW NO-BREAK SPACE}% "
           "\N{ALMOST EQUAL TO} 4 \N{RIGHTWARDS ARROW} 5 "
           "\N{GREATER-THAN OR EQUAL TO} 6 \N{LESS-THAN OR EQUAL TO} 7")
    assert pdf_safe(raw) == "Rs. 215.29 bn, Q2-FY26 top-line, -3 % ~ 4 -> 5 >= 6 <= 7"


def test_leaves_drawable_text_alone():
    text = "NII up 7.4% \N{EM DASH} margins steady \N{BULLET} 4.30%"
    assert pdf_safe(text) == text
