"""The courier shipping label, as a PDF.

The standard thermal label is 4 x 6 inches: courier and payment type, the waybill as a Code 128 barcode, the routing
(sort) code and destination pincode in large type, who it goes to, what is inside, the order number as a barcode, and
where to return it. Only details the shop actually has are printed (nothing about tax: that belongs on the bill).
`a4` prints the same label, at the same size, at the top of an A4 sheet for a desk printer.
"""
import io
from pathlib import Path

from app.utils.timezone import from_stored

FONT_DIR = Path(__file__).resolve().parents[1] / "assets" / "fonts"
REGULAR, BOLD = "BlussitSans", "BlussitSans-Bold"
WIDTH_MM, HEIGHT_MM = 101.6, 152.4  # 4 x 6 inches
MARGIN_MM = 4.0
MAX_ITEMS = 4


def _fonts() -> None:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    if REGULAR not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(REGULAR, str(FONT_DIR / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont(BOLD, str(FONT_DIR / "DejaVuSans-Bold.ttf")))


def _wrap(text: str, font: str, size: float, width: float, limit: int) -> list[str]:
    """Lines no wider than `width`; a word that is itself too long is cut, and a last line that overflows ends in "..."."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    lines: list[str] = []
    line = ""
    for word in str(text).split():
        while stringWidth(word, font, size) > width:
            cut = len(word)
            while cut > 1 and stringWidth(word[:cut], font, size) > width:
                cut -= 1
            if line:
                lines.append(line)
                line = ""
            lines.append(word[:cut])
            word = word[cut:]
        trial = f"{line} {word}".strip()
        if stringWidth(trial, font, size) <= width:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    if len(lines) > limit:
        last = lines[limit - 1]
        while last and stringWidth(f"{last}...", font, size) > width:
            last = last[:-1]
        lines = lines[: limit - 1] + [f"{last}..."]
    return lines


def build_label(order: dict, cfg: dict, sort_code: str = "", size: str = "4x6") -> bytes:
    from reportlab.graphics.barcode import code128
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.pdfgen import canvas

    _fonts()
    booking = order.get("courier_booking") or {}
    waybill = str(booking.get("waybill") or "")
    a = order["address"]
    cod = order["payment"]["method"] == "cod"
    width, height, margin = WIDTH_MM * mm, HEIGHT_MM * mm, MARGIN_MM * mm
    inner = width - 2 * margin

    buf = io.BytesIO()
    page = A4 if size == "a4" else (width, height)
    c = canvas.Canvas(buf, pagesize=page)
    c.setTitle(f"Shipping label {order['order_no']}")
    if size == "a4":
        c.translate(10 * mm, page[1] - height - 10 * mm)

    left, right = margin, width - margin
    y = height - margin

    def text(x: float, yy: float, value: str, size_: float = 9, bold: bool = False, align: str = "left") -> None:
        c.setFont(BOLD if bold else REGULAR, size_)
        {"left": c.drawString, "right": c.drawRightString, "center": c.drawCentredString}[align](x, yy, str(value))

    def block(value: str, size_: float, limit: int, bold: bool = False, leading: float | None = None) -> None:
        nonlocal y
        for line in _wrap(value, BOLD if bold else REGULAR, size_, inner, limit):
            y -= leading or size_ * 1.28
            text(left, y, line, size_, bold)

    def rule(gap: float = 2.2 * mm) -> None:
        nonlocal y
        y -= gap
        c.setLineWidth(0.8)
        c.line(left, y, right, y)

    def barcode(value: str, bar_height: float, max_width: float, x_center: float) -> None:
        nonlocal y
        unit = code128.Code128(value, barWidth=1, barHeight=bar_height, quiet=0)
        bar = min(0.55 * mm, max_width / unit.width)  # as wide as the space allows, for an easy scan
        code = code128.Code128(value, barWidth=bar, barHeight=bar_height, quiet=0)
        y -= bar_height
        code.drawOn(c, x_center - code.width / 2, y)

    c.setLineWidth(1)
    c.rect(margin / 2, margin / 2, width - margin, height - margin)

    # courier, shipping mode and date
    y -= 6 * mm
    text(left, y, "DELHIVERY", 15, True)
    booked = from_stored(booking.get("booked_at") or order["created_at"])
    text(right, y + 3.2 * mm, "Surface", 8, True, "right")
    text(right, y - 0.4 * mm, booked.strftime("%d %b %Y"), 8, False, "right")
    rule()

    # how it is paid: the one thing the delivery person must not miss
    band = 11 * mm
    y -= band + 1.5 * mm
    label = f"COD  -  COLLECT ₹{int(round(order['total'])):,}" if cod else "PREPAID  -  DO NOT COLLECT CASH"
    if cod:
        c.rect(left, y, inner, band, fill=1, stroke=0)
        c.setFillGray(1)
    else:
        c.setLineWidth(1.4)
        c.rect(left, y, inner, band, fill=0, stroke=1)
    text(width / 2, y + 3.7 * mm, label, 14 if cod else 11.5, True, "center")
    c.setFillGray(0)

    # waybill
    y -= 2.5 * mm
    barcode(waybill, 17 * mm, inner - 6 * mm, width / 2)
    y -= 4.6 * mm
    text(width / 2, y, f"AWB  {waybill}", 11, True, "center")
    rule()

    # routing code and destination pincode, large
    y -= 7.6 * mm
    place = f"{a['city']}, {a['state']}"
    text(right, y, a["pincode"], 20, True, "right")
    room = inner - stringWidth(a["pincode"], BOLD, 20) - 4 * mm
    head = sort_code or place
    size_ = 14.0
    while size_ > 8 and stringWidth(head, BOLD, size_) > room:
        size_ -= 0.5
    text(left, y + 0.8 * mm, head, size_, True)
    rule(2.6 * mm)

    # deliver to
    y -= 0.5 * mm
    block("DELIVER TO", 7.5, 1, True, 3.8 * mm)
    name_size = 13.0
    while name_size > 10 and stringWidth(a["name"], BOLD, name_size) > inner:
        name_size -= 0.5
    block(a["name"], name_size, 2, True)
    # The address is never cut off (the parcel could not be delivered): a long one is set smaller instead.
    street = ", ".join(x for x in (a.get("line1"), a.get("line2"), a.get("landmark")) if x)
    street_size = 10.0
    while street_size > 7.5 and len(_wrap(street, REGULAR, street_size, inner, 99)) > 4:
        street_size -= 0.5
    long_address = len(_wrap(street, REGULAR, street_size, inner, 99)) > 3
    block(street, street_size, 8)
    block(f"{place} - {a['pincode']}", 10.5, 2, True)
    block("Phone: " + ", ".join(x for x in (a.get("phone"), a.get("alt_phone")) if x), 10.5, 1, True)
    rule()

    # what is inside
    y -= 4 * mm
    text(left, y, f"Order {order['order_no']}", 9, True)
    parcel = booking.get("parcel") or {}
    facts = []
    if parcel.get("weight_grams"):
        facts.append(f"{parcel['weight_grams']} g")
    if all(parcel.get(k) for k in ("length_cm", "width_cm", "height_cm")):
        facts.append("{:g} x {:g} x {:g} cm".format(parcel["length_cm"], parcel["width_cm"], parcel["height_cm"]))
    text(right, y, "  |  ".join(facts), 8, False, "right")
    items = order.get("items") or []
    shown = 2 if long_address else MAX_ITEMS  # the address gets the room first
    for item in items[:shown]:
        name = " ".join(x for x in (item.get("name"), item.get("size_label")) if x)
        y -= 3.7 * mm
        text(left, y, _wrap(name, REGULAR, 8.5, inner - 14 * mm, 1)[0], 8.5)
        text(right, y, f"Qty {item['qty']}", 8.5, True, "right")
    if len(items) > shown:
        y -= 3.7 * mm
        text(left, y, f"+ {len(items) - shown} more items", 8.5)

    # the bottom is fixed: order barcode, then where to send it back
    seller = [x for x in (cfg.get("legal_name"), cfg.get("address"), f"Phone: {cfg['phone']}" if cfg.get("phone") else "") if x]
    back = []
    for i, part in enumerate(seller):
        back += _wrap(part, BOLD if i == 0 else REGULAR, 8, inner, 2 if i == 1 else 1)
    footer_top = margin + 1.5 * mm + len(back) * 3.5 * mm + (4.5 * mm if back else 0)
    if y - 13 * mm > footer_top + 2 * mm:  # only when it fits without crowding the items
        y = footer_top + 14 * mm
        barcode(order["order_no"], 8.5 * mm, inner * 0.6, width / 2)
        y -= 3.2 * mm
        text(width / 2, y, order["order_no"], 7.5, False, "center")
    if back:
        y = footer_top
        c.setLineWidth(0.8)
        c.line(left, y, right, y)
        y -= 3.8 * mm
        text(left, y, "IF UNDELIVERED, RETURN TO", 7.5, True)
        for i, line in enumerate(back):
            y -= 3.5 * mm
            text(left, y, line, 8, i == 0)

    c.showPage()
    c.save()
    return buf.getvalue()
