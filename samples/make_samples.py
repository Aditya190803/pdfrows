"""Generate sample PDFs for manual and automated testing.

    python samples/make_samples.py [outdir]

Creates:
  bank_statement.pdf     2-page statement, Debit/Credit columns, header repeated per page
  bank_statement_2.pdf   same bank layout, different month and data (template re-use)
  invoice.pdf            invoice with header block, line items and totals
  scanned.pdf            image-only page (no selectable text) for the rejection path
  wrapped_statement.pdf  long descriptions that wrap onto extra lines
  two_line_header.pdf    column headers split over two lines ("Unit" / "Price")
  no_header.pdf          a table with no header row
  scanned_statement.pdf  a real statement page as a picture (for the OCR path)
  encrypted.pdf          password-protected statement (password: secret)
"""
import io
import random
import sys
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

W, H = A4


def _statement_rows(month: int, n: int, seed: int):
    rnd = random.Random(seed)
    bal = 2500.00
    rows = []
    descs = ["Grocery Mart", "Salary ACME Ltd", "Electric Co bill", "Coffee House",
             "Transfer to savings", "Online Bookstore", "Fuel Station 24", "Refund Shoe Store",
             "Mobile recharge", "Rent payment"]
    for i in range(n):
        d = f"{(i % 28) + 1:02d}/{month:02d}/2026"
        desc = descs[rnd.randrange(len(descs))]
        amt = round(rnd.uniform(3, 900), 2)
        if desc.startswith(("Salary", "Refund")):
            bal += amt
            rows.append((d, desc, "", f"{amt:,.2f}", f"{bal:,.2f}"))
        else:
            bal -= amt
            rows.append((d, desc, f"{amt:,.2f}", "", f"{bal:,.2f}"))
    return rows


def bank_statement(path: Path, month: int = 11, seed: int = 1, n: int = 45):
    rows = _statement_rows(month, n, seed)
    c = canvas.Canvas(str(path), pagesize=A4)
    xs = {"date": 40, "desc": 115, "debit": 380, "credit": 455, "bal": 545}  # debit/credit/bal right-aligned

    def header(page):
        c.setFont("Helvetica-Bold", 16)
        c.drawString(40, H - 50, "Example Community Bank")
        c.setFont("Helvetica", 9)
        c.drawString(40, H - 66, "12 Sample Street, Springfield")
        c.drawString(40, H - 90, "Account holder: Jane Example")
        c.drawRightString(545, H - 90, f"Statement period: 01/{month:02d}/2026 - 30/{month:02d}/2026")
        c.drawString(40, H - 104, "Account number: 0000 1234 5678")
        c.setFont("Helvetica-Bold", 9)
        y = H - 135
        c.drawString(xs["date"], y, "Date")
        c.drawString(xs["desc"], y, "Description")
        c.drawRightString(xs["debit"], y, "Debit")
        c.drawRightString(xs["credit"], y, "Credit")
        c.drawRightString(xs["bal"], y, "Balance")
        c.line(40, y - 4, 545, y - 4)
        c.setFont("Helvetica", 9)
        return y - 18

    page = 1
    y = header(page)
    for r in rows:
        if y < 70:
            c.setFont("Helvetica", 8)
            c.drawCentredString(W / 2, 40, f"Page {page}")
            c.showPage()
            page += 1
            y = header(page)
        c.drawString(xs["date"], y, r[0])
        c.drawString(xs["desc"], y, r[1])
        if r[2]:
            c.drawRightString(xs["debit"], y, r[2])
        if r[3]:
            c.drawRightString(xs["credit"], y, r[3])
        c.drawRightString(xs["bal"], y, r[4])
        y -= 15
    c.setFont("Helvetica-Bold", 9)
    c.drawString(xs["desc"], y - 6, "Closing balance")
    c.drawRightString(xs["bal"], y - 6, rows[-1][4])
    c.setFont("Helvetica", 8)
    c.drawCentredString(W / 2, 40, f"Page {page}")
    c.save()
    return rows


def invoice(path: Path):
    items = [
        ("WID-100", "Blue widget, large", "4", "12.50", "50.00"),
        ("WID-210", "Red widget, small", "10", "3.25", "32.50"),
        ("SRV-001", "Installation service", "2", "45.00", "90.00"),
        ("CAB-05", "Cable 5m", "3", "7.99", "23.97"),
        ("SRV-010", "Annual support plan", "1", "120.00", "120.00"),
    ]
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setFont("Helvetica-Bold", 20)
    c.drawString(40, H - 60, "INVOICE")
    c.setFont("Helvetica", 10)
    c.drawString(40, H - 90, "Sample Supplies Co.")
    c.drawRightString(555, H - 90, "Invoice #: INV-2026-0042")
    c.drawString(40, H - 104, "1 Demo Road, Testville")
    c.drawRightString(555, H - 104, "Date: 03/12/2026")
    c.drawString(40, H - 140, "Bill to: Example Retail Ltd")

    y = H - 180
    c.setFont("Helvetica-Bold", 10)
    c.drawString(40, y, "SKU")
    c.drawString(120, y, "Item")
    c.drawRightString(380, y, "Qty")
    c.drawRightString(470, y, "Unit Price")
    c.drawRightString(555, y, "Amount")
    c.setFont("Helvetica", 10)
    y -= 20
    for sku, item, qty, unit, amt in items:
        c.drawString(40, y, sku)
        c.drawString(120, y, item)
        c.drawRightString(380, y, qty)
        c.drawRightString(470, y, unit)
        c.drawRightString(555, y, amt)
        y -= 16
    y -= 10
    c.drawRightString(470, y, "Subtotal")
    c.drawRightString(555, y, "316.47")
    c.drawRightString(470, y - 16, "Tax 10%")
    c.drawRightString(555, y - 16, "31.65")
    c.setFont("Helvetica-Bold", 10)
    c.drawRightString(470, y - 32, "Total")
    c.drawRightString(555, y - 32, "348.12")
    c.setFont("Helvetica", 8)
    c.drawString(40, 60, "Thank you for your business. Payment due within 30 days.")
    c.save()
    return items


def scanned(path: Path):
    """A page that contains only a raster image of 'text' -> no selectable text."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (1240, 1754), "white")
    d = ImageDraw.Draw(img)
    for i in range(30):
        d.text((100, 120 + i * 45), f"01/11/2026   Scanned row {i}    123.45", fill="black")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    c = canvas.Canvas(str(path), pagesize=A4)
    c.drawImage(ImageReader(buf), 0, 0, W, H)
    c.save()


WRAP_DESCS = [
    ("Card purchase", "SUPERMARKET 123 MAIN STREET SPRINGFIELD REF 99812"),
    ("Salary", None),
    ("Standing order", "RENT FLAT 4B TO J LANDLORD MONTHLY"),
    ("Direct debit", "ELECTRICITY SUPPLY ACCOUNT 55120 NOVEMBER"),
    ("Cash withdrawal", None),
    ("Transfer", "TO SAVINGS ACCOUNT 0099 HOLIDAY FUND|SECOND LINE OF NOTES"),
]


def wrapped_statement(path: Path, n: int = 24, seed: int = 3):
    """Rows whose description wraps onto one or two extra lines (other columns blank).
    Returns the expected rows with the wrapped text joined by spaces."""
    rnd = random.Random(seed)
    c = canvas.Canvas(str(path), pagesize=A4)
    expected = []
    bal = 1000.0

    def header():
        c.setFont("Helvetica-Bold", 14)
        c.drawString(40, H - 50, "Wrapped Bank plc")
        c.setFont("Helvetica-Bold", 9)
        y = H - 90
        c.drawString(40, y, "Date")
        c.drawString(100, y, "Details")
        c.drawRightString(420, y, "Paid out")
        c.drawRightString(490, y, "Paid in")
        c.drawRightString(560, y, "Balance")
        c.setFont("Helvetica", 9)
        return y - 16

    y = header()
    for i in range(n):
        head, more = WRAP_DESCS[rnd.randrange(len(WRAP_DESCS))]
        extra = more.split("|") if more else []
        if y - 12 * len(extra) < 60:
            c.showPage()
            y = header()
        amt = round(rnd.uniform(5, 500), 2)
        inflow = head in ("Salary",)
        bal += amt if inflow else -amt
        row = [f"{(i % 28) + 1:02d} Nov", head, "" if inflow else f"{amt:.2f}",
               f"{amt:.2f}" if inflow else "", f"{bal:,.2f}"]
        c.drawString(40, y, row[0])
        c.drawString(100, y, head)
        if row[2]:
            c.drawRightString(420, y, row[2])
        if row[3]:
            c.drawRightString(490, y, row[3])
        c.drawRightString(560, y, row[4])
        for line in extra:
            y -= 11
            c.drawString(100, y, line)
        expected.append([row[0], " ".join([head] + extra), row[2], row[3], row[4]])
        y -= 16
    c.setFont("Helvetica", 8)
    c.drawString(40, 40, "Wrapped Bank plc is a sample. Calls may be recorded.")
    c.save()
    return expected


def two_line_header(path: Path):
    items = [("A-1", "Bolts", "100", "0.10", "10.00"), ("A-2", "Nuts", "200", "0.05", "10.00"),
             ("B-7", "Washers", "50", "0.02", "1.00")]
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(40, H - 50, "Purchase order PO-77")
    c.setFont("Helvetica-Bold", 10)
    y = H - 100
    for x, a, b, right in [(40, "Part", "No.", False), (140, "", "Description", False),
                           (360, "", "Quantity", True), (450, "Unit", "Price", True), (540, "Line", "Total", True)]:
        draw = c.drawRightString if right else c.drawString
        if a:
            draw(x, y, a)
        draw(x, y - 11, b)
    c.setFont("Helvetica", 10)
    y -= 30
    for it in items:
        c.drawString(40, y, it[0])
        c.drawString(140, y, it[1])
        c.drawRightString(360, y, it[2])
        c.drawRightString(450, y, it[3])
        c.drawRightString(540, y, it[4])
        y -= 15
    c.save()
    return items


def no_header(path: Path):
    rows = [(f"2026-10-{d:02d}", f"Meter reading {d}", f"{1000 + d * 7}", f"{d * 1.5:.2f}") for d in range(1, 11)]
    c = canvas.Canvas(str(path), pagesize=A4)
    c.setFont("Helvetica", 10)
    y = H - 60
    for r in rows:
        c.drawString(50, y, r[0])
        c.drawString(150, y, r[1])
        c.drawRightString(400, y, r[2])
        c.drawRightString(500, y, r[3])
        y -= 16
    c.save()
    return rows


def scanned_statement(path: Path, dpi: int = 200):
    """Render a text statement page to a picture and wrap it in an image-only PDF."""
    import pypdfium2 as pdfium

    src = path.with_name(path.stem + "_src.pdf")
    rows = bank_statement(src, month=10, seed=11, n=12)
    doc = pdfium.PdfDocument(str(src))
    img = doc[0].render(scale=dpi / 72, grayscale=True).to_pil()
    doc.close()
    src.unlink()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)
    c = canvas.Canvas(str(path), pagesize=A4)
    c.drawImage(ImageReader(buf), 0, 0, W, H)
    c.save()
    return rows


def encrypted(path: Path, password: str = "secret"):  # noqa: S107 (sample file)
    from reportlab.lib import pdfencrypt

    tmp = path.with_name(path.stem + "_plain.pdf")
    rows = bank_statement(tmp, month=9, seed=5, n=8)
    tmp.unlink()
    enc = pdfencrypt.StandardEncryption(password, canPrint=1)
    c = canvas.Canvas(str(path), pagesize=A4, encrypt=enc)
    c.setFont("Helvetica-Bold", 9)
    y = H - 135
    for x, t, right in [(40, "Date", False), (115, "Description", False), (380, "Debit", True),
                        (455, "Credit", True), (545, "Balance", True)]:
        (c.drawRightString if right else c.drawString)(x, y, t)
    c.setFont("Helvetica", 9)
    y -= 18
    for r in rows:
        c.drawString(40, y, r[0])
        c.drawString(115, y, r[1])
        if r[2]:
            c.drawRightString(380, y, r[2])
        if r[3]:
            c.drawRightString(455, y, r[3])
        c.drawRightString(545, y, r[4])
        y -= 15
    c.save()
    return rows


def main(outdir: str = None):
    out = Path(outdir or Path(__file__).parent)
    out.mkdir(parents=True, exist_ok=True)
    bank_statement(out / "bank_statement.pdf", month=11, seed=1)
    bank_statement(out / "bank_statement_2.pdf", month=12, seed=7, n=30)
    invoice(out / "invoice.pdf")
    scanned(out / "scanned.pdf")
    wrapped_statement(out / "wrapped_statement.pdf")
    two_line_header(out / "two_line_header.pdf")
    no_header(out / "no_header.pdf")
    scanned_statement(out / "scanned_statement.pdf")
    encrypted(out / "encrypted.pdf")
    print(f"Wrote sample PDFs to {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
