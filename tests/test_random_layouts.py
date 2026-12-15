"""Generated tables with random column counts, widths, alignments, gaps, page breaks,
empty cells and text that wraps onto extra lines. Every one must come back exactly as
it was drawn."""
import random

import pytest
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas

import pdfrows

WORDS = ("alpha beta gamma delta store market rent fuel coffee salary refund transfer card online "
         "service fee interest tax widget cable plan support north south east west").split()
HEADS = ("Date Ref Code Description Details Item Name Payee Narrative Qty Quantity Rate Price Amount "
         "Debit Credit Balance Total Tax Fee Units").split()


def _value(kind, rnd, i):
    if kind == "date":
        return f"{rnd.randint(1, 28):02d}/{rnd.randint(1, 12):02d}/20{rnd.randint(20, 29)}"
    if kind == "num":
        v = rnd.uniform(-5000, 50000) if rnd.random() < 0.2 else rnd.uniform(0, 9999)
        return f"{v:,.2f}"
    if kind == "int":
        return str(rnd.randint(1, 999))
    if kind == "id":
        return f"{rnd.randint(10000, 99999)}"
    return " ".join(rnd.choice(WORDS) for _ in range(rnd.randint(1, 4))).capitalize()


def make_table(path, seed):
    rnd = random.Random(seed)
    size = landscape(A4) if rnd.random() < 0.3 else A4
    W, H = size
    ncols = rnd.randint(2, 7)
    kinds = ["date" if rnd.random() < 0.6 else "id"]  # an always-filled key column first
    kinds += [rnd.choice(["text", "num", "num", "int", "text"]) for _ in range(ncols - 1)]
    font = rnd.choice([8, 9, 10, 11])
    header = rnd.random() < 0.8
    nrows = rnd.randint(3, 70)
    heads = rnd.sample(HEADS, ncols)
    rows = []
    for i in range(nrows):
        r = [_value(k, rnd, i) for k in kinds]
        for k in range(1, ncols):   # some empty cells, but never in the key column
            if kinds[k] == "num" and rnd.random() < 0.25:
                r[k] = ""
        rows.append(r)
    rows[0] = [_value(k, rnd, 0) for k in kinds]     # two full rows so every column
    rows[-1] = [_value(k, rnd, 0) for k in kinds]    # has an anchor even without a header
    # wrapped text: extra lines under some rows, only in text columns
    text_cols = [k for k in range(ncols) if kinds[k] == "text"]
    wraps = [[] for _ in rows]
    if text_cols and rnd.random() < 0.4:
        for i in range(nrows):
            if rnd.random() < 0.25:
                k = rnd.choice(text_cols)
                wraps[i] = [(k, " ".join(rnd.choice(WORDS) for _ in range(rnd.randint(1, 3))))
                            for _ in range(rnd.randint(1, 2))]

    # column positions from the widest content, with a random gap
    widths = []
    for k in range(ncols):
        cells = [r[k] for r in rows] + ([heads[k]] if header else [])
        cells += [t for w in wraps for kk, t in w if kk == k]
        widths.append(max(stringWidth(c, "Helvetica-Bold", font) for c in cells))
    gap = rnd.uniform(font * 1.6, font * 4)
    total = sum(widths) + gap * (ncols - 1)
    if total > W - 60:
        pytest.skip("generated table too wide for the page")
    x = rnd.uniform(30, W - 30 - total)
    lefts = []
    for w in widths:
        lefts.append(x)
        x += w + gap
    right = [kinds[k] in ("num", "int") for k in range(ncols)]

    c = canvas.Canvas(str(path), pagesize=size)

    def draw_row(y, values, bold=False):
        c.setFont("Helvetica-Bold" if bold else "Helvetica", font)
        for k, v in enumerate(values):
            if not v:
                continue
            if right[k]:
                c.drawRightString(lefts[k] + widths[k], y, v)
            else:
                c.drawString(lefts[k], y, v)

    def page_top():
        c.setFont("Helvetica-Bold", font + 5)
        c.drawString(30, H - 40, f"Report {seed}")
        y = H - 80
        if header:
            draw_row(y, heads, bold=True)
            y -= font * 1.8
        return y

    y = page_top()
    pitch = font * rnd.uniform(1.5, 2.2)
    expected = []
    for r, w in zip(rows, wraps):
        if y - font * 1.15 * len(w) < 50:
            c.showPage()
            y = page_top()
        draw_row(y, r)
        exp = list(r)
        for k, text in w:
            y -= font * 1.15
            draw_row(y, [text if kk == k else "" for kk in range(ncols)])
            exp[k] = f"{exp[k]} {text}".strip()
        expected.append(exp)
        y -= pitch
    c.save()
    return (heads if header else None), expected


@pytest.mark.parametrize("seed", range(150))
def test_random_table_round_trip(tmp_path, seed):
    path = tmp_path / f"t{seed}.pdf"
    heads, rows = make_table(path, seed)
    t = pdfrows.detect_table(path)
    if heads:
        assert [c.label for c in t.columns] == heads
    assert t.rows == rows
