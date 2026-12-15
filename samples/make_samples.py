"""Generate sample PDFs for manual and automated testing.

    python samples/make_samples.py [outdir]

Creates:
  bank_statement.pdf     2-page statement, Debit/Credit columns, header repeated per page
  bank_statement_2.pdf   same bank layout, different month and data (template re-use)
  invoice.pdf            invoice with header block, line items and totals
  scanned.pdf            image-only page (no selectable text) for the rejection path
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


def main(outdir: str = None):
    out = Path(outdir or Path(__file__).parent)
    out.mkdir(parents=True, exist_ok=True)
    bank_statement(out / "bank_statement.pdf", month=11, seed=1)
    bank_statement(out / "bank_statement_2.pdf", month=12, seed=7, n=30)
    invoice(out / "invoice.pdf")
    scanned(out / "scanned.pdf")
    print(f"Wrote sample PDFs to {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
