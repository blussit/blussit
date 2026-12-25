"""Customer bills (PDF invoices) in Blussit's name.

Without a GSTIN the document is a plain INVOICE with no tax lines and says the seller is not registered under GST.
Once a GSTIN is saved in Shop Settings, NEW invoices become TAX INVOICES: the price is tax-inclusive, tax is split out per line
(CGST + SGST inside the seller's state, IGST outside). An invoice's seller details and tax mode are frozen at the moment its number is
issued, so changing settings later never rewrites a bill a customer already has.
"""
import asyncio
import io
from datetime import timedelta
from pathlib import Path
from typing import Any

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument

from app.core.exceptions import ConflictException, NotFoundException
from app.services.shop_catalog_service import ShopCatalogService, now
from app.utils.timezone import from_stored

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"


def bill_ready(order: dict) -> bool:
    """A bill exists only for an order that was delivered (a later return keeps it; a cancelled or returned-to-sender order never had one)."""
    return order["status"] == "delivered" or (order["status"] == "returned" and any(e.get("status") == "delivered" for e in order.get("timeline") or []))

GST_STATE_CODES = {
    "Jammu and Kashmir": "01", "Himachal Pradesh": "02", "Punjab": "03", "Chandigarh": "04", "Uttarakhand": "05", "Haryana": "06", "Delhi": "07", "Rajasthan": "08",
    "Uttar Pradesh": "09", "Bihar": "10", "Sikkim": "11", "Arunachal Pradesh": "12", "Nagaland": "13", "Manipur": "14", "Mizoram": "15", "Tripura": "16",
    "Meghalaya": "17", "Assam": "18", "West Bengal": "19", "Jharkhand": "20", "Odisha": "21", "Chhattisgarh": "22", "Madhya Pradesh": "23", "Gujarat": "24",
    "Dadra and Nagar Haveli and Daman and Diu": "26", "Maharashtra": "27", "Karnataka": "29", "Goa": "30", "Lakshadweep": "31", "Kerala": "32", "Tamil Nadu": "33",
    "Puducherry": "34", "Andaman and Nicobar Islands": "35", "Telangana": "36", "Andhra Pradesh": "37", "Ladakh": "38",
}


def invoice_date(inv: dict) -> str:
    """The date printed on the bill, in Indian time (the stored instant is UTC, so an order at 3 AM IST is still the day before in UTC)."""
    return from_stored(inv["issued_at"]).strftime("%d %b %Y")


def inr(n: float) -> str:
    n = round(float(n), 2)
    whole, frac = divmod(abs(n), 1)
    digits = str(int(whole))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        digits = ",".join(parts + [tail])
    cents = f".{int(round(frac * 100)):02d}" if frac else ""
    return f"{'-' if n < 0 else ''}₹{digits}{cents}"


def _split(net: float, rate: float) -> tuple[float, float]:
    taxable = net / (1 + rate / 100) if rate else net
    return round(taxable, 2), round(net - taxable, 2)


def build_invoice_data(order: dict, inv: dict) -> dict:
    """All the numbers on the bill (pure, so it is testable without rendering). `inv` is the frozen seller snapshot."""
    tax_mode = inv["tax_mode"] == "tax"
    seller_code = (inv.get("gstin") or "")[:2]
    dest_code = GST_STATE_CODES.get(order["address"]["state"], "")
    intra = bool(seller_code) and seller_code == dest_code
    subtotal = float(order["subtotal"])
    discount = float(order.get("discount") or 0)
    rows: list[dict[str, Any]] = []
    for line in order["items"]:
        net = float(line["line_total"]) - (discount * float(line["line_total"]) / subtotal if subtotal else 0) - float(line.get("coupon_share") or 0)
        if line["kind"] == "combo" and tax_mode:
            comps = line.get("components") or []
            weight = sum(float(c.get("price") or 0) * c["qty"] for c in comps) or 1
            taxable = tax = 0.0
            for c in comps:
                share = net * (float(c.get("price") or 0) * c["qty"]) / weight
                t, x = _split(share, float(c.get("gst_rate") or 0))
                taxable, tax = taxable + t, tax + x
            rate = None
        else:
            rate = float(line.get("gst_rate") or 0) if tax_mode else 0
            taxable, tax = _split(net, rate) if tax_mode else (round(net, 2), 0.0)
        rows.append({"name": line["name"], "size": line.get("size_label", ""), "hsn": line.get("hsn") or "", "qty": line["qty"], "unit": float(line["unit_price"]), "gross": float(line["line_total"]), "net": round(net, 2), "taxable": round(taxable, 2), "tax": round(tax, 2), "rate": rate})
    extras = []
    principal = max(rows, key=lambda r: r["net"]) if rows else None
    for label, amount in (("Shipping", float(order.get("shipping_fee") or 0)), ("Cash On Delivery Fee", float(order.get("cod_fee") or 0))):
        if amount > 0:
            rate = (principal["rate"] or 18.0) if (tax_mode and principal) else 0
            t, x = _split(amount, rate) if tax_mode else (amount, 0.0)
            extras.append({"name": label, "taxable": t, "tax": x, "net": amount, "rate": rate if tax_mode else None})
    tax_total = round(sum(r["tax"] for r in rows) + sum(e["tax"] for e in extras), 2)
    return {"tax_mode": tax_mode, "intra": intra, "rows": rows, "extras": extras, "tax_total": tax_total, "cgst": round(tax_total / 2, 2) if intra else 0.0, "sgst": round(tax_total - round(tax_total / 2, 2), 2) if intra else 0.0, "igst": 0.0 if intra else tax_total, "total": float(order["total"]), "dest_code": dest_code}


class ShopInvoiceService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.catalog = ShopCatalogService(db)

    async def ensure(self, order: dict) -> dict:
        """The order's invoice record; issued (number + frozen seller details) the first time it is needed and never changed after."""
        if not bill_ready(order):
            raise ConflictException("Your bill is available once the order is delivered")
        if order.get("invoice"):
            return order["invoice"]
        cfg = await self.catalog.get_settings()
        seq = (await self.db.shop_counters.find_one_and_update({"_id": "invoice"}, {"$inc": {"seq": 1}}, upsert=True, return_document=ReturnDocument.AFTER))["seq"]
        gstin = (cfg.get("gstin") or "").strip() or None
        inv = {"number": f"{cfg.get('invoice_prefix') or 'BLS'}-{int(seq):06d}", "issued_at": now(), "tax_mode": "tax" if gstin else "plain", "gstin": gstin, "legal_name": cfg.get("legal_name") or "Blussit", "address": cfg.get("address") or "", "phone": cfg.get("phone") or "", "email": cfg.get("email") or ""}
        # Atomic claim: if two requests race, one number wins and the other is discarded (a gap in numbers is acceptable, a duplicate is not).
        row = await self.db.shop_orders.find_one_and_update({"_id": order["_id"], "invoice": {"$exists": False}}, {"$set": {"invoice": inv}}, return_document=ReturnDocument.AFTER)
        if row:
            return row["invoice"]
        return (await self.db.shop_orders.find_one({"_id": order["_id"]}))["invoice"]

    async def pdf_for(self, order_id: str, customer_id: str | None = None) -> tuple[bytes, str]:
        if not ObjectId.is_valid(order_id):
            raise NotFoundException("Order not found")
        q: dict = {"_id": ObjectId(order_id)}
        if customer_id:
            q["customer_id"] = customer_id
        order = await self.db.shop_orders.find_one(q)
        if not order:
            raise NotFoundException("Order not found")
        inv = await self.ensure(order)
        data = build_invoice_data(order, inv)
        # ReportLab is CPU-bound and synchronous: off the event loop so one invoice never stalls every other request.
        return await asyncio.to_thread(render_pdf, order, inv, data), f"Blussit-Invoice-{inv['number']}.pdf"


def render_pdf(order: dict, inv: dict, data: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    if "BlussitSans" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("BlussitSans", str(FONT_DIR / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("BlussitSans-Bold", str(FONT_DIR / "DejaVuSans-Bold.ttf")))
        pdfmetrics.registerFontFamily("BlussitSans", normal="BlussitSans", bold="BlussitSans-Bold")
    navy, grey, rule = colors.HexColor("#0E1A33"), colors.HexColor("#5F6878"), colors.HexColor("#D9DEE8")
    base = ParagraphStyle("b", fontName="BlussitSans", fontSize=9, leading=12.5, textColor=navy)
    small = ParagraphStyle("s", parent=base, fontSize=8, leading=11, textColor=grey)
    h1 = ParagraphStyle("h1", parent=base, fontName="BlussitSans-Bold", fontSize=20, leading=24)
    title = ParagraphStyle("t", parent=base, fontName="BlussitSans-Bold", fontSize=13, leading=16, alignment=2)
    right = ParagraphStyle("r", parent=base, alignment=2)
    bold = ParagraphStyle("bd", parent=base, fontName="BlussitSans-Bold")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=16 * mm, bottomMargin=16 * mm, title=f"Invoice {inv['number']}", author=inv["legal_name"])
    W = A4[0] - 32 * mm
    tax = data["tax_mode"]
    story: list = []

    seller_lines = [inv["address"], f"Phone: {inv['phone']}" if inv["phone"] else "", inv["email"], f"GSTIN: {inv['gstin']}" if inv["gstin"] else "Not registered under GST. No tax is charged on this invoice."]
    head = Table([[[Paragraph(inv["legal_name"], h1), Paragraph("<br/>".join(x for x in seller_lines if x), small)], [Paragraph("TAX INVOICE" if tax else "INVOICE", title), Paragraph(f"Invoice No: <b>{inv['number']}</b><br/>Date: {invoice_date(inv)}<br/>Order: {order['order_no']}", right)]]], colWidths=[W * 0.58, W * 0.42])
    head.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, 0), 0.8, navy), ("BOTTOMPADDING", (0, 0), (-1, 0), 8)]))
    story += [head, Spacer(1, 6 * mm)]

    a = order["address"]
    pay = order["payment"]
    paid_text = {"online": "Paid online" if pay.get("status") in ("paid", "refunded") else "Online payment", "cod": "Cash on delivery"}.get(pay["method"], pay["method"])
    meta = Table([[Paragraph("<b>Bill To / Ship To</b>", base), Paragraph("<b>Payment</b>", base)], [Paragraph(f"{a['name']}<br/>{', '.join(x for x in (a.get('line1'), a.get('line2'), a.get('landmark')) if x)}<br/>{a['city']}, {a['state']} {a['pincode']}<br/>Phone: {a['phone']}", base), Paragraph(paid_text + (f"<br/>Ref: {pay['razorpay_payment_id']}" if pay.get("razorpay_payment_id") else "") + (f"<br/>Place of supply: {a['state']} ({data['dest_code']})" if tax and data["dest_code"] else ""), base)]], colWidths=[W * 0.58, W * 0.42])
    meta.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOTTOMPADDING", (0, 0), (-1, 0), 3)]))
    story += [meta, Spacer(1, 6 * mm)]

    def cell(t, st=base):
        return Paragraph(t, st)

    if tax:
        header = ["#", "Item", "HSN", "Qty", "Rate", "Taxable", "GST", "Amount"]
        widths = [W * f for f in (0.05, 0.31, 0.09, 0.06, 0.11, 0.13, 0.11, 0.14)]
    else:
        header = ["#", "Item", "Qty", "Rate", "Amount"]
        widths = [W * f for f in (0.06, 0.52, 0.08, 0.16, 0.18)]
    rows = [[cell(f"<b>{h}</b>", right if h not in ("#", "Item", "HSN") else base) for h in header]]
    for i, r in enumerate(data["rows"], 1):
        name = f"{r['name']}" + (f"<br/><font size=7 color='#5F6878'>{r['size']}</font>" if r["size"] else "")
        if tax:
            rows.append([cell(str(i)), cell(name), cell(r["hsn"] or "-"), cell(str(r["qty"]), right), cell(inr(r["unit"]), right), cell(inr(r["taxable"]), right), cell(inr(r["tax"]) + (f"<br/><font size=7 color='#5F6878'>{r['rate']:g}%</font>" if r["rate"] is not None else ""), right), cell(inr(r["net"]), right)])
        else:
            rows.append([cell(str(i)), cell(name), cell(str(r["qty"]), right), cell(inr(r["unit"]), right), cell(inr(r["gross"]), right)])
    for e in data["extras"]:
        if tax:
            rows.append([cell(""), cell(e["name"]), cell("-"), cell("", right), cell("", right), cell(inr(e["taxable"]), right), cell(inr(e["tax"]) + f"<br/><font size=7 color='#5F6878'>{e['rate']:g}%</font>", right), cell(inr(e["net"]), right)])
        else:
            rows.append([cell(""), cell(e["name"]), cell("", right), cell("", right), cell(inr(e["net"]), right)])
    items = Table(rows, colWidths=widths, repeatRows=1)
    items.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, 0), 0.8, navy), ("LINEBELOW", (0, 1), (-1, -1), 0.3, rule), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story += [items, Spacer(1, 4 * mm)]

    tot: list[list[Any]] = [[cell("Items Total", right), cell(inr(order["subtotal"]), right)]]
    if order.get("discount"):
        tot.append([cell(f"Discount{' (' + order['discount_label'] + ')' if order.get('discount_label') else ''}", right), cell("-" + inr(order["discount"]), right)])
    if order.get("coupon_discount"):
        tot.append([cell(f"Coupon ({order['coupon_code']})", right), cell("-" + inr(order["coupon_discount"]), right)])
    if tax:
        if data["intra"]:
            tot += [[cell("CGST (included)", right), cell(inr(data["cgst"]), right)], [cell("SGST (included)", right), cell(inr(data["sgst"]), right)]]
        else:
            tot.append([cell("IGST (included)", right), cell(inr(data["igst"]), right)])
    tot.append([cell("<b>Total</b>", right), cell(f"<b>{inr(order['total'])}</b>", right)])
    tt = Table(tot, colWidths=[W * 0.78, W * 0.22])
    tt.setStyle(TableStyle([("LINEABOVE", (0, -1), (-1, -1), 0.8, navy), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]))
    story += [tt, Spacer(1, 8 * mm)]
    notes = ["Prices are in Indian rupees and include all applicable taxes." if tax else "No GST is charged: the seller is not registered under GST.", "This is a computer-generated invoice and needs no signature."]
    story.append(Paragraph("<br/>".join(notes), small))
    doc.build(story)
    return buf.getvalue()
