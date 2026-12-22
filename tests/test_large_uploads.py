"""Uploads over the host's 4.5 MB limit are read in the browser instead.

The JavaScript under test is the page's own: the ``reader`` block of
static/index.html, run in Node. Those tests are skipped where Node is missing
(GitHub's runners have it). pdf.js itself is stubbed.
"""
import io
import json
import os
import re
import shutil
import subprocess

import pytest
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

import app as app_module
from extractor import read_document
from page_layout import compact_page

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
with open(os.path.join(ROOT, "static", "index.html"), encoding="utf-8") as f:
    PAGE = f.read()
READER = re.search(r'<script id="reader">\n(.*?)</script>', PAGE, re.S).group(1)

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="Node is not installed")
UPRIGHT = [1, 0, 0, -1, 0, 540]         # pdf.js viewport of a 540-point-high page


def js(expression, setup=""):
    """Evaluate ``expression`` (it may be a promise) after the page's reader script."""
    code = f"{READER}\n{setup}\n(async()=>console.log(JSON.stringify(await ({expression}))))()"
    done = subprocess.run([NODE, "-e", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def item(text, x, y, size=11, width=None, **more):
    """A pdf.js text item, y measured from the bottom of the page."""
    width = stringWidth(text, "Helvetica", size) if width is None else width
    return {"str": text, "transform": [size, 0, 0, size, x, y], "width": width, "height": size,
            "hasEOL": False, **more}


def grid(*items, view=UPRIGHT):
    return js(f"pageText({json.dumps(items)},{json.dumps(view)})")


# --------------------------------------------------------------------- server

def test_limit_matches_what_the_host_accepts():
    assert app_module.MAX_UPLOAD_MB == 4.5
    assert app_module.app.config["MAX_CONTENT_LENGTH"] == 4_500_000
    assert "const MAX_BODY=4.5e6" in PAGE           # the page checks the same number first


def test_oversized_body_gets_a_json_413(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    r = app_module.app.test_client().post("/api/generate", data={
        "company": "X", "document": (io.BytesIO(b"1" * 4_600_000), "deck.txt")}, content_type="multipart/form-data")
    assert r.status_code == 413
    assert r.get_json()["error"] == "Uploaded file is too large (max 4.5 MB)."


# ----------------------------------------------------------------------- page

def test_pdfjs_is_pinned_and_hash_checked():
    """The page also has an API-key field, so nothing from a CDN runs unverified."""
    assert re.search(r"npm/pdfjs-dist@\d+\.\d+\.\d+/legacy/build/", READER)
    assert len(re.findall(r"\['pdf(?:\.worker)?\.min\.mjs','sha256-[A-Za-z0-9+/]{43}='\]", READER)) == 2
    assert "fetch(PDFJS+file,{integrity})" in READER
    assert not re.search(r'<script[^>]+src=', PAGE)


def test_page_scripts_parse_in_older_safari():
    """A regex lookbehind stops the whole script on iPhones before iOS 16.4."""
    assert "(?<=" not in PAGE and "(?<!" not in PAGE


def test_untrusted_text_is_escaped():
    assert "${esc(f.name)}" in PAGE and "${esc(err.message)}" in PAGE and "${esc(name)}" in PAGE


@needs_node
@pytest.mark.parametrize("name,size,refused", [
    ("deck.pdf", 7_300_000, False),         # read in the browser
    ("deck.PDF", 80_000_000, False),
    ("deck.pdf", 3_200_000, False),
    ("ledger.csv", 4_480_000, False),
    ("ledger.csv", 5_200_000, True),
])
def test_size_is_checked_before_uploading(name, size, refused):
    problem = js(f"sizeProblem({{name:{json.dumps(name)},size:{size}}})")
    assert bool(problem) is refused
    if refused:
        assert "5.2 MB" in problem and "4.5 MB" in problem and "PDF" in problem


@needs_node
def test_uploads_near_the_limit_leave_room_for_the_form_fields():
    assert js("[fitsUpload({size:4490000}),fitsUpload({size:4499000})]") == [True, False]


@needs_node
@pytest.mark.parametrize("status,expected", [
    (413, "4.5 MB limit"), (504, "took too long"), (502, "error 502"), (500, "error 500")])
def test_host_errors_get_specific_messages(status, expected):
    assert expected in js(f"failureMessage({status})")


# ------------------------------------------------------------- reading a page

@needs_node
def test_words_land_in_columns():
    text = grid(item("Profit after tax", 40, 445), item("1,701.9", 300, 445), item("1,598.5", 380, 445),
                item("Particulars", 40, 470), item("Q2FY27", 302, 470), item("Q1FY27", 382, 470))
    assert compact_page(text) == "Particulars   Q2FY27   Q1FY27\nProfit after tax   1,701.9   1,598.5"


@needs_node
def test_superscripts_join_their_line():
    sentence = item("CET-1 ratio of 16.35%", 40, 400, 20)
    mark = item("1", 40 + sentence["width"], 406, 13)
    assert compact_page(grid(mark, sentence)) == "CET-1 ratio of 16.35%1"


@needs_node
def test_axis_labels_in_one_item_are_spread_over_their_bars():
    """pdf.js returns a tight row of labels as one string. Home First p38."""
    text = grid(item("Mar'24 Mar'25 Mar'26", 100, 100, 9, width=160),
                item("21,215", 101, 200, 9), item("25,213", 158, 220, 9), item("43,565", 215, 300, 9))
    assert compact_page(text) == "Mar'24: 21,215   Mar'25: 25,213   Mar'26: 43,565"


@needs_node
def test_rotated_text_uses_reading_order():
    sideways = {"str": "Q1FY20", "transform": [0, 11, -11, 0, 300, 100], "width": 40, "height": 11, "hasEOL": True}
    assert grid(item("Collections 98.7%", 40, 400, hasEOL=True), sideways) == "Collections 98.7%\nQ1FY20\n"


@needs_node
def test_page_with_a_rotate_flag_is_read_upright():
    """/Rotate 90: the text is drawn sideways and the viewport turns it back."""
    turned = [{**item("PAT", 0, 0), "transform": [0, 11, -11, 0, 100, 40]},
              {**item("1,701.9", 0, 0), "transform": [0, 11, -11, 0, 100, 240]}]
    assert compact_page(grid(*turned, view=[0, 1, 1, 0, 0, 0])) == "PAT   1,701.9"


@needs_node
def test_browser_and_server_read_a_page_alike(tmp_path):
    """The same page through the JavaScript grid and through pypdf."""
    drawn = []

    def text(x, y, s, size=11):
        c.setFont("Helvetica", size)
        c.drawString(x, y, s)
        drawn.append(item(s, x, y, size))

    path = str(tmp_path / "deck.pdf")
    c = canvas.Canvas(path, pagesize=(960, 540))
    text(40, 500, "Quarterly and annual results", 18)
    for i, row in enumerate([("Particulars", "Q2FY27", "Q1FY27", "FY26", "FY25"),
                             ("Total income", "5,670.4", "5,398.4", "19,227.2", "15,392.0"),
                             ("Profit after tax", "1,701.9", "1,598.5", "5,403.8", "3,820.7")]):
        for x, cell in zip((40, 300, 400, 560, 660), row):
            text(x, 460 - 22 * i, cell)
    for i, (label, value, y) in enumerate((("FY24", "39,634", 200), ("FY25", "48,053", 240), ("FY26", "54,236", 270))):
        text(100 + 80 * i, 150, label)
        text(97 + 80 * i, y, value)
    c.save()

    page = compact_page(grid(*drawn))
    assert "Profit after tax   1,701.9   1,598.5   5,403.8   3,820.7" in page.split("\n")
    assert "FY24: 39,634   FY25: 48,053   FY26: 54,236" in page.split("\n")
    assert f"--- page 1 ---\n{page}" == read_document(path)


# ---------------------------------------------------------- reading a document

def _stub(pages="[[]]", fail=""):
    """A stand-in for pdf.js with the given text items on each page."""
    return f"""
    const PAGES={pages}, FAIL={json.dumps(fail)}; let destroyed=0;
    pdfjs=Promise.resolve({{getDocument:()=>({{destroy(){{destroyed++}},
      promise:FAIL?Promise.reject(Object.assign(new Error('x'),{{name:FAIL}})):Promise.resolve({{numPages:PAGES.length,
        getPage:async n=>({{getTextContent:async()=>({{items:PAGES[n-1]}}),cleanup(){{}},
          getViewport:()=>({{transform:{json.dumps(UPRIGHT)}}})}})}})}})}});
    const deck=new File(['%PDF'],'Q2 deck.PDF'), seen=[];
    const attempt=p=>p.then(()=>'no error',e=>e.message);"""


@needs_node
def test_large_pdf_becomes_a_text_file_with_page_markers(tmp_path):
    pages = json.dumps([[item("Revenue", 40, 400), item("5,361", 300, 400)], [item("Thank you", 40, 400)]])
    out = js("readPdf(deck,(n,of)=>seen.push([n,of])).then(async f=>({name:f.name,text:await f.text(),seen,destroyed}))",
             _stub(pages))
    assert out["name"] == "Q2 deck.txt"
    assert out["seen"] == [[1, 2], [2, 2]]          # progress for the user
    assert out["destroyed"] == 1
    path = tmp_path / out["name"]
    path.write_text(out["text"], encoding="utf-8")
    assert read_document(str(path)) == "--- page 1 ---\nRevenue   5,361\n--- page 2 ---\nThank you"


@needs_node
@pytest.mark.parametrize("stub,expected", [
    (_stub(fail="PasswordException"), "password-protected"),
    (_stub(fail="InvalidPDFException"), "could not be read"),
    (_stub("[[],[]]"), "is a scan"),
    (_stub(f"[[{json.dumps(item('x' * 100, 40, 400))}]]") + "PAGES[0][0].str='9'.repeat(4.6e6);", "too long (1 pages)"),
    ("const deck=new File(['x'],'d.pdf'),attempt=p=>p.then(()=>'',e=>e.message);"
     "globalThis.fetch=async()=>{throw new TypeError('blocked')};", "PDF reader could not be loaded"),
])
def test_unreadable_pdfs_say_what_to_do(stub, expected):
    assert expected in js("attempt(readPdf(deck,()=>{}))", stub)


@needs_node
def test_long_run_of_numbers_does_not_freeze_the_tab():
    """A pattern that can split "5,670.4" several ways takes exponential time once a word follows."""
    run = " ".join(["5,670.4"] * 60)
    assert js(f"[NUMBERS.test({json.dumps(run)}),NUMBERS.test({json.dumps(run + ' crore')})]") == [True, False]
