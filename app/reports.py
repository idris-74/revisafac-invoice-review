"""PDF and Excel reports for the invoice review service."""

import io
import re
from datetime import date
from xml.sax.saxutils import escape

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


SEVERITY_LABEL = {"high": "ALTA", "medium": "MEDIA", "low": "BAJA"}
SEVERITY_COLOR = {
    "high": colors.HexColor("#C0392B"),
    "medium": colors.HexColor("#D68910"),
    "low": colors.HexColor("#7F8C8D"),
}


def _pdf_text(value) -> str:
    """Escape untrusted invoice/client text for ReportLab's Paragraph markup."""
    return escape("" if value is None else str(value))


def _excel_value(value):
    """Keep invoice-provided strings as text instead of executable formulas."""
    if isinstance(value, str) and re.match(r"^\s*[=+@\-]", value):
        return "'" + value
    return value


def _append_row(sheet, values):
    sheet.append([_excel_value(value) for value in values])


def _money(amount, currency=None) -> str:
    if amount is None:
        return "No calculado"
    code = (currency or "moneda no indicada").upper()
    return f"{amount:,.2f} {code}"


def _confidence_label(confidence: str) -> str:
    if confidence == "calculated":
        return "Diferencia aritmética calculada; revisar original"
    return "Candidato a revisión; no confirmado"


def build_pdf_report(client_name: str, invoices: list, anomalies: list) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=1.8 * cm, bottomMargin=1.8 * cm)
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle("RevisaFacTitle", parent=styles["Title"], fontSize=19, leading=23)
    story = [
        Paragraph("Revisión de facturas de proveedores", title_style),
        Paragraph(f"Empresa: {_pdf_text(client_name)}", styles["Normal"]),
        Paragraph(f"Fecha del informe: {date.today().strftime('%d/%m/%Y')}", styles["Normal"]),
        Paragraph(f"Facturas incluidas: {len(invoices)}", styles["Normal"]),
        Spacer(1, 14),
        Paragraph("Resumen", styles["Heading1"]),
    ]

    calculated = [item for item in anomalies if item.confidence == "calculated"]
    review = [item for item in anomalies if item.confidence != "calculated"]
    summary = [
        ["Indicador", "Resultado"],
        ["Diferencias aritméticas calculadas (revisar original)", str(len(calculated))],
        ["Coincidencias o variaciones por revisar", str(len(review))],
    ]
    table = Table(summary, colWidths=[12 * cm, 5 * cm], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#34495E")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#D5D8DC")),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
    ]))
    story.extend([
        table,
        Spacer(1, 10),
        Paragraph(
            "Estos resultados son señales obtenidas de los campos extraídos y corregidos. "
            "No prueban por sí solos un doble pago, un incumplimiento ni un importe recuperable. "
            "Contrasta cada candidato con el original, descuentos, impuestos, condiciones de compra "
            "y registro de pagos antes de actuar.",
            styles["Normal"],
        ),
        Spacer(1, 16),
    ])

    if not anomalies:
        story.append(Paragraph(
            "No se detectaron candidatos con las reglas actuales sobre los documentos incluidos. "
            "Esto no certifica que las facturas estén libres de errores.",
            styles["Normal"],
        ))
    else:
        story.append(Paragraph("Hallazgos para revisar", styles["Heading1"]))
        for i, item in enumerate(anomalies, start=1):
            severity = SEVERITY_LABEL.get(item.severity, str(item.severity).upper())
            heading = ParagraphStyle(
                f"FindingHeading{i}", parent=styles["Heading3"],
                textColor=SEVERITY_COLOR.get(item.severity, colors.black),
            )
            story.append(Paragraph(f"{i}. [{severity}] {_pdf_text(item.description)}", heading))
            story.append(Paragraph(f"Estado: {_pdf_text(_confidence_label(item.confidence))}", styles["Normal"]))
            story.append(Paragraph(f"Proveedor: {_pdf_text(item.supplier)}", styles["Normal"]))
            story.append(Paragraph(f"Detalle: {_pdf_text(item.detail)}", styles["Normal"]))
            if item.estimated_impact is not None:
                label = "Diferencia calculada" if item.confidence == "calculated" else "Importe asociado (no ahorro confirmado)"
                story.append(Paragraph(f"{label}: {_pdf_text(_money(item.estimated_impact, item.currency))}", styles["Normal"]))
            if item.source_files:
                files = ", ".join(_pdf_text(name) for name in item.source_files)
                story.append(Paragraph(f"Documentos de origen: {files}", styles["Normal"]))
            story.append(Spacer(1, 9))

    story.extend([
        Spacer(1, 10),
        Paragraph("Alcance y método", styles["Heading2"]),
        Paragraph(
            "La herramienta aplica reglas deterministas a los datos extraídos o corregidos. "
            "La extracción puede equivocarse, especialmente en documentos escaneados; los cambios "
            "de precio no normalizan unidades, descuentos ni contratos. Este informe es una revisión "
            "operativa preliminar y no sustituye asesoramiento fiscal, contable o jurídico.",
            styles["Normal"],
        ),
    ])
    doc.build(story)
    return buf.getvalue()


def build_excel_report(client_name: str, invoices: list, anomalies: list) -> bytes:
    wb = openpyxl.Workbook()
    summary = wb.active
    summary.title = "Resumen"
    summary["A1"] = "RevisaFac · Revisión de facturas de proveedores"
    summary["A1"].font = Font(bold=True, size=16, color="34495E")
    _append_row(summary, ["Empresa", client_name or "Cliente"])
    _append_row(summary, ["Fecha del informe", date.today().strftime("%d/%m/%Y")])
    _append_row(summary, ["Facturas incluidas", len(invoices)])
    _append_row(summary, ["Diferencias aritméticas calculadas; revisar original", sum(a.confidence == "calculated" for a in anomalies)])
    _append_row(summary, ["Coincidencias o variaciones por revisar", sum(a.confidence != "calculated" for a in anomalies)])
    _append_row(summary, ["Interpretación", "Los hallazgos son señales del lote; no prueban doble pago ni dinero recuperable."])
    _append_row(summary, ["Siguiente paso", "Contrastar cada fila con la factura original, condiciones y registro de pagos."])
    summary.column_dimensions["A"].width = 56
    summary.column_dimensions["B"].width = 86
    for row in summary.iter_rows():
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    summary.freeze_panes = "A2"

    ws1 = wb.create_sheet("Hallazgos")
    headers = [
        "Estado", "Prioridad", "Categoría", "Proveedor", "Descripción", "Detalle",
        "Diferencia / importe asociado (no ahorro)", "Moneda", "Documentos",
    ]
    _append_row(ws1, headers)
    for cell in ws1[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="34495E")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    severity_fill = {
        "high": PatternFill("solid", fgColor="F5B7B1"),
        "medium": PatternFill("solid", fgColor="FAE5B4"),
        "low": PatternFill("solid", fgColor="EAECEE"),
    }
    for item in anomalies:
        _append_row(ws1, [
            _confidence_label(item.confidence),
            SEVERITY_LABEL.get(item.severity, item.severity),
            item.category,
            item.supplier,
            item.description,
            item.detail,
            item.estimated_impact,
            item.currency,
            ", ".join(item.source_files or []),
        ])
        ws1.cell(row=ws1.max_row, column=2).fill = severity_fill.get(item.severity, PatternFill())
        for cell in ws1[ws1.max_row]:
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    for i, width in enumerate([36, 12, 20, 24, 42, 60, 34, 12, 32], start=1):
        ws1.column_dimensions[get_column_letter(i)].width = width
    ws1.freeze_panes = "A2"
    ws1.auto_filter.ref = ws1.dimensions
    ws1.append([])
    _append_row(ws1, ["RESUMEN", "", "", "", "", "", "", "", ""])
    ws1.cell(row=ws1.max_row, column=1).font = Font(bold=True)
    _append_row(ws1, ["Diferencias aritméticas calculadas", sum(a.confidence == "calculated" for a in anomalies)])
    _append_row(ws1, ["Candidatos a revisión", sum(a.confidence != "calculated" for a in anomalies)])
    _append_row(ws1, ["Nota", "Los importes asociados no son ahorros confirmados ni dinero recuperado."])

    ws2 = wb.create_sheet("Detalle_lineas")
    headers2 = ["Archivo", "Proveedor", "Nº factura", "Fecha", "Moneda", "Descripción", "Cantidad", "Precio unitario", "Total"]
    _append_row(ws2, headers2)
    for cell in ws2[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="34495E")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for inv in invoices:
        if not inv.line_items:
            _append_row(ws2, [inv.source_file, inv.supplier, inv.invoice_number, inv.invoice_date,
                              inv.currency, "(sin líneas detectadas)", None, None, None])
        for item in inv.line_items:
            _append_row(ws2, [inv.source_file, inv.supplier, inv.invoice_number, inv.invoice_date,
                              inv.currency, item.description, item.quantity, item.unit_price, item.total])
    for i, width in enumerate([24, 24, 16, 14, 12, 46, 12, 16, 16], start=1):
        ws2.column_dimensions[get_column_letter(i)].width = width
    ws2.freeze_panes = "A2"
    ws2.auto_filter.ref = ws2.dimensions

    ws3 = wb.create_sheet("Facturas")
    headers3 = ["Archivo", "Proveedor", "Nº factura", "Fecha", "Moneda", "Total factura", "Método extracción", "Avisos"]
    _append_row(ws3, headers3)
    for cell in ws3[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="34495E")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for inv in invoices:
        _append_row(ws3, [inv.source_file, inv.supplier, inv.invoice_number, inv.invoice_date,
                          inv.currency, inv.grand_total, inv.extraction_method, "; ".join(inv.warnings)])
    for i, width in enumerate([24, 24, 16, 14, 12, 18, 18, 60], start=1):
        ws3.column_dimensions[get_column_letter(i)].width = width
    ws3.freeze_panes = "A2"
    ws3.auto_filter.ref = ws3.dimensions

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
