"""A6 parking ticket as PDF (ReportLab) with a scannable QR code.

The QR code encodes the ticket's verification URL, so a gate attendant (or the
barrier) can scan it and open /verify/<receipt_id> to check that it is genuine.
"""

from __future__ import annotations

import os
from datetime import datetime

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A6
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
ASPHALT = HexColor("#23272B")
SIGN_BLUE = HexColor("#1F5FBF")
MUTED = HexColor("#5B636B")
RULE = HexColor("#D5D9DC")

_fonts_ready = False


def _fonts():
    """Overpass includes the ₹ glyph, which the built-in PDF fonts do not."""
    global _fonts_ready
    if not _fonts_ready:
        pdfmetrics.registerFont(TTFont("Overpass", os.path.join(FONT_DIR, "Overpass-Regular.ttf")))
        pdfmetrics.registerFont(TTFont("Overpass-Bold", os.path.join(FONT_DIR, "Overpass-Bold.ttf")))
        _fonts_ready = True


def generate_receipt_pdf(*, receipt_id: str, plate: str, vehicle_type_label: str, hours: int,
                         rate: float, total: float, entry_time: datetime, exit_time: datetime,
                         output_dir: str, verify_url: str, multiplier: float = 1.0,
                         tariff_label: str = "", booking_ref: str = "", bay: str = "",
                         customer_name: str = "", zone: str = "Lot A") -> str:
    _fonts()
    os.makedirs(output_dir, exist_ok=True)
    path = os.path.join(output_dir, f"{receipt_id}.pdf")
    c = canvas.Canvas(path, pagesize=A6)
    c.setTitle(f"ParkVision ticket {receipt_id}")
    w, h = A6
    m = 18

    # Header: blue "P" sign + name
    c.setFillColor(SIGN_BLUE)
    c.roundRect(m, h - 46, 28, 28, 4, fill=1, stroke=0)
    c.setFillColor(HexColor("#FFFFFF"))
    c.setFont("Overpass-Bold", 20)
    c.drawCentredString(m + 14, h - 39, "P")
    c.setFillColor(ASPHALT)
    c.setFont("Overpass-Bold", 13)
    c.drawString(m + 36, h - 30, "ParkVision")
    c.setFont("Overpass", 8)
    c.setFillColor(MUTED)
    c.drawString(m + 36, h - 42, f"{zone} parking ticket")

    y = h - 64
    c.setStrokeColor(RULE)
    c.line(m, y, w - m, y)

    # Plate in an HSRP-style box
    y -= 34
    c.setStrokeColor(ASPHALT)
    c.setLineWidth(1.4)
    c.roundRect(m, y, w - 2 * m, 26, 3, fill=0, stroke=1)
    c.setFillColor(ASPHALT)
    c.setFont("Overpass-Bold", 16)
    c.drawCentredString(w / 2, y + 8, _spaced_plate(plate))

    def row(label: str, value: str, bold: bool = False):
        nonlocal y
        y -= 15
        c.setFont("Overpass", 8.5)
        c.setFillColor(MUTED)
        c.drawString(m, y, label)
        c.setFont("Overpass-Bold" if bold else "Overpass", 9)
        c.setFillColor(ASPHALT)
        c.drawRightString(w - m, y, value)

    y -= 4
    if bay:
        row("Bay", bay, bold=True)
    if customer_name:
        row("Name", customer_name)
    row("Vehicle", vehicle_type_label)
    row("From", entry_time.strftime("%d %b %Y, %I:%M %p"))
    row("Until", exit_time.strftime("%d %b %Y, %I:%M %p"))
    row("Rate", f"₹{rate:.2f} per hour" + (f"  ({multiplier:.2f}×)" if abs(multiplier - 1) > 0.005 else ""))
    if tariff_label:
        row("Tariff", tariff_label)
    row("Hours", str(hours))

    y -= 10
    c.setStrokeColor(RULE)
    c.line(m, y, w - m, y)
    y -= 20
    c.setFont("Overpass-Bold", 11)
    c.drawString(m, y, "Total paid")
    c.setFont("Overpass-Bold", 15)
    c.drawRightString(w - m, y, f"₹{total:.2f}")

    # QR code
    size = 74
    qr = QrCodeWidget(verify_url)
    x1, y1, x2, y2 = qr.getBounds()
    d = Drawing(size, size, transform=[size / (x2 - x1), 0, 0, size / (y2 - y1), 0, 0])
    d.add(qr)
    renderPDF.draw(d, c, m - 4, 22)
    c.setFont("Overpass-Bold", 9)
    c.setFillColor(ASPHALT)
    c.drawString(m + size + 4, 76, receipt_id)
    c.setFont("Overpass", 7.5)
    c.setFillColor(MUTED)
    if booking_ref:
        c.drawString(m + size + 4, 64, f"Booking {booking_ref}")
    c.drawString(m + size + 4, 50, "Scan at the barrier, or keep")
    c.drawString(m + size + 4, 40, "this ticket on your dashboard.")
    c.drawString(m + size + 4, 26, "Demo ticket: no real payment.")

    c.showPage()
    c.save()
    return path


def _spaced_plate(plate: str) -> str:
    """PB32AB1234 -> PB 32 AB 1234 (how plates are printed)."""
    import re
    m = re.match(r"^([A-Z]{2})(\d{1,2})([A-Z]{0,3})(\d{4})$", plate or "")
    if not m:
        return plate or "-"
    return " ".join(p for p in m.groups() if p)
