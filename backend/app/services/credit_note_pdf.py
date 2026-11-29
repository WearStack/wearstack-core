import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.models import GstDocument, Refund, ReturnItem, SaleItem, SaleReturn
from app.services.invoice_pdf import LINE, NAVY, _rs, invoice_timestamp

REASONS = {
    "wrong_size": "Wrong size",
    "defective": "Defective or damaged",
    "not_as_described": "Not as described",
    "changed_mind": "Customer changed their mind",
    "other": "Other",
}


def build_credit_note_pdf(
    doc: GstDocument,
    ret: SaleReturn,
    original_invoice_number: str,
    original_date: str,
    lines: list[tuple[ReturnItem, SaleItem]],
    refunds: list[Refund],
    interstate: bool,
    exchange_invoice_number: str | None,
) -> bytes:
    styles = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=styles["Normal"], fontSize=8, leading=10)
    bold = ParagraphStyle("bold", parent=small, fontName="Helvetica-Bold")
    title = ParagraphStyle(
        "title", parent=styles["Title"], fontSize=15, textColor=NAVY, alignment=0, spaceAfter=2
    )
    seller, buyer = doc.seller, doc.buyer
    buf = io.BytesIO()
    pdf = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
        title=f"Credit Note {doc.number}",
    )
    story: list[object] = [
        Paragraph(seller["business_name"], title),
        Paragraph(
            f"{seller['store_name']} ({seller['store_code']})"
            + (f" &middot; {seller['address']}" if seller.get("address") else "")
            + f"<br/>GSTIN: {seller.get('gstin') or 'Not registered'} &middot; "
            f"State code: {seller['state_code']}",
            small,
        ),
        Spacer(1, 4 * mm),
        Paragraph("CREDIT NOTE", bold),
    ]
    meta = Table(
        [
            [
                Paragraph(
                    f"<b>Credit note no:</b> {doc.number}<br/>"
                    f"<b>Date:</b> {invoice_timestamp(ret.issued_at)}",
                    small,
                ),
                Paragraph(
                    f"<b>Against invoice:</b> {original_invoice_number}<br/>"
                    f"<b>Invoice date:</b> {original_date}",
                    small,
                ),
            ],
            [
                Paragraph(
                    f"<b>Issued to:</b> {buyer['name']}"
                    + (f"<br/>Phone: {buyer['phone']}" if buyer.get("phone") else "")
                    + (f"<br/>GSTIN: {buyer['gstin']}" if buyer.get("gstin") else ""),
                    small,
                ),
                Paragraph(
                    f"<b>Reason:</b> {REASONS.get(ret.reason_code, ret.reason_code)}"
                    + (f"<br/>{ret.note}" if ret.note else "")
                    + (
                        f"<br/><b>Exchanged for invoice:</b> {exchange_invoice_number}"
                        if exchange_invoice_number
                        else ""
                    ),
                    small,
                ),
            ],
        ],
        colWidths=[95 * mm, 91 * mm],
    )
    meta.setStyle(
        TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BOX", (0, 0), (-1, -1), 0.5, LINE)])
    )
    story += [meta, Spacer(1, 4 * mm)]

    rows: list[list[object]] = [["#", "Item", "HSN", "Qty", "Taxable", "GST %", "Tax", "Amount"]]
    for n, (r, i) in enumerate(lines, 1):
        rows.append(
            [
                str(n),
                Paragraph(f"{i.product_name}<br/>{i.variant_label} &middot; {i.sku}", small),
                i.hsn_code or "-",
                str(r.quantity),
                _rs(r.taxable_value),
                f"{i.tax_rate:g}",
                _rs(r.cgst + r.sgst + r.igst),
                _rs(r.line_total),
            ]
        )
    table = Table(rows, colWidths=[7, 70, 18, 10, 24, 14, 20, 23], repeatRows=1)
    table._argW = [w * mm for w in table._argW]
    table.setStyle(
        TableStyle(
            [
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("ALIGN", (3, 0), (-1, -1), "RIGHT"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LINEBELOW", (0, 0), (-1, -1), 0.25, LINE),
            ]
        )
    )
    story += [table, Spacer(1, 4 * mm)]

    totals = [["Taxable value", _rs(ret.taxable_total)]]
    if interstate:
        totals.append(["IGST", _rs(ret.igst_total)])
    else:
        totals += [["CGST", _rs(ret.cgst_total)], ["SGST", _rs(ret.sgst_total)]]
    if ret.round_off:
        totals.append(["Round off", _rs(ret.round_off)])
    totals.append(["TOTAL CREDIT (Rs.)", _rs(ret.total)])
    tt = Table(totals, colWidths=[40 * mm, 30 * mm], hAlign="RIGHT")
    tt.setStyle(
        TableStyle(
            [
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("LINEABOVE", (0, -1), (-1, -1), 0.75, NAVY),
            ]
        )
    )
    story += [tt, Spacer(1, 4 * mm)]
    paid_back = ", ".join(
        f"{r.method.upper()} Rs.{_rs(r.amount)}" + (f" (ref {r.reference})" if r.reference else "")
        for r in refunds
    )
    if exchange_invoice_number:
        settle = f"Set against the new invoice {exchange_invoice_number}" + (
            f"; refunded: {paid_back}" if paid_back else ""
        )
    else:
        settle = f"Refunded: {paid_back or 'None'}"
    story += [
        Paragraph(f"<b>Settlement:</b> {settle}", small),
        Spacer(1, 6 * mm),
        Paragraph(
            "Issued for goods returned against the invoice above, at the price and GST rate "
            "charged on that invoice. This is a computer-generated credit note.",
            small,
        ),
    ]
    pdf.build(story)
    return buf.getvalue()
