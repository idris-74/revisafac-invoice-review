
"""
Invoice Audit Benchmark Generator V2
------------------------------------
Genera facturas sintéticas adversariales para probar:
- extracción de campos
- extracción de line items
- layouts variados
- OCR/lectura de PDFs
- validaciones matemáticas
- detección de anomalías
- confidence/review routing

Salida:
  benchmark/
    invoices/*.pdf
    ground_truth.json
    manifest.json
    README.md

Uso:
  python invoice_benchmark_v2.py --count 100 --seed 20260906 --out benchmark

Dependencias:
  pip install reportlab
Opcional para rasterizar/crear versiones scan-like:
  pip install pillow
"""

from __future__ import annotations

import argparse
import json
import os
import random
import string
from dataclasses import dataclass, asdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, KeepTogether
)

PAGE_W, PAGE_H = A4
EURO = "EUR"
random.seed(20260906)

MONTHS = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"
]

SUPPLIERS = [
    ("Suministros Hosteleros Iberia S.L.", "B63421879"),
    ("Embalajes del Sur S.A.", "A45678912"),
    ("Limpiezas Industriales Levante S.L.", "B87654321"),
    ("Alimentos Mediterráneo S.L.", "B12345678"),
    ("Consultoría Técnica Ruiz", "22334455X"),
    ("TecnoServicios Valencia S.L.", "B76543210"),
    ("Oficina y Papel Levante S.L.", "B54637281"),
]

CUSTOMERS = [
    ("Clínica Dental Valencia S.L.", "B90817263"),
    ("Restauración Turia S.L.", "B81726354"),
    ("Construcciones Costa Este S.A.", "A73645182"),
    ("Servicios Médicos Levante S.L.", "B62531497"),
    ("Comercial Mediterránea S.L.", "B51426378"),
]

PRODUCTS = [
    ("Aceite de Oliva Virgen Extra 5L", 34.80),
    ("Harina de Trigo Fuerza 25kg", 18.90),
    ("Arroz D.O. 5kg", 11.75),
    ("Caja Cartón Estándar", 1.20),
    ("Caja Cartón Canal B 400x300x250", 1.44),
    ("Detergente Multiusos 5kg", 12.50),
    ("Kit profesional de limpieza industrial para superficies de acero inoxidable y zonas de alto tránsito", 45.00),
    ("Servicio de consultoría y desarrollo de automatización documental", 850.00),
    ("Mantenimiento mensual de infraestructura cloud", 420.00),
]

STYLES = getSampleStyleSheet()
NORMAL = ParagraphStyle("Normal9", parent=STYLES["Normal"], fontName="Helvetica", fontSize=8.5, leading=11)
SMALL = ParagraphStyle("Small8", parent=NORMAL, fontSize=7.5, leading=9)
CENTER = ParagraphStyle("Center8", parent=SMALL, alignment=TA_CENTER)
RIGHT = ParagraphStyle("Right8", parent=SMALL, alignment=TA_RIGHT)
TITLE = ParagraphStyle("Title16", parent=STYLES["Heading1"], fontName="Helvetica-Bold", fontSize=15, leading=18)
BOXTITLE = ParagraphStyle("BoxTitle8", parent=SMALL, fontName="Helvetica-Bold")


def q(v: float) -> float:
    return float(Decimal(str(v)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def money(v: float, symbol=True) -> str:
    s = f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} €" if symbol else s


def date_fmt(d: date, mode: str) -> str:
    if mode == "slash":
        return d.strftime("%d/%m/%Y")
    if mode == "dash":
        return d.strftime("%d-%m-%Y")
    if mode == "iso":
        return d.strftime("%Y-%m-%d")
    if mode == "long":
        return f"{d.day} de {MONTHS[d.month-1]} de {d.year}"
    if mode == "short":
        return d.strftime("%d/%m/%y")
    return d.strftime("%d/%m/%Y")


def invoice_number(i: int) -> str:
    return f"INV-2026-{i:04d}"


@dataclass
class Line:
    description: str
    quantity: float
    unit_price: float
    vat_rate: float
    discount_rate: float = 0.0
    declared_total: float | None = None

    @property
    def gross(self):
        return q(self.quantity * self.unit_price)

    @property
    def discount(self):
        return q(self.gross * self.discount_rate)

    @property
    def net(self):
        return q(self.gross - self.discount)

    @property
    def total(self):
        return q(self.declared_total if self.declared_total is not None else self.net)


def make_case(i: int, rng: random.Random) -> dict[str, Any]:
    supplier = rng.choice(SUPPLIERS)
    customer = rng.choice(CUSTOMERS)
    issue_date = date(2026, 1, 1) + timedelta(days=rng.randint(0, 240))
    due_date = issue_date + timedelta(days=rng.choice([15, 30, 45, 60]))

    case_types = [
        "iva_mixto", "irpf", "descuentos", "sin_tabla",
        "descripcion_larga", "abono", "marca_comercial",
        "boxed", "multi_column", "ambiguous_labels",
        "math_error", "wrong_total", "date_ambiguity", "missing_field"
    ]
    case = case_types[(i - 1) % len(case_types)]

    # 1–5 line items
    n = rng.randint(1, 5)
    lines = []
    for _ in range(n):
        name, price = rng.choice(PRODUCTS)
        qty = rng.choice([1, 2, 3, 5, 6, 10, 12, 20, 40])
        vat = rng.choice([0.21, 0.10, 0.04])
        discount = rng.choice([0, 0, 0, 0.05, 0.10])
        lines.append(Line(name, qty, price, vat, discount))

    # Force meaningful cases.
    if case == "iva_mixto":
        lines = [
            Line("Menú degustación 4 platos", 4, 28.00, 0.10),
            Line("Botella vino reserva", 5, 22.00, 0.21),
            Line("Agua mineral 1L", 20, 1.80, 0.10),
        ]
    elif case == "irpf":
        lines = [Line("Consultoría técnica y desarrollo de software", 40, 30.00, 0.21)]
    elif case == "descuentos":
        lines = [Line("Caja Cartón Estándar", 100, 1.20, 0.21, 0.10)]
    elif case == "abono":
        lines = [Line("Caja Cartón Canal B 400x300x250 (devolución)", -8, 1.44, 0.21)]
    elif case == "descripcion_larga":
        lines = [
            Line("Kit completo de limpieza industrial profesional para superficies de acero inoxidable y zonas de alto tránsito, incluye desengrasante concentrado y bayetas", 5, 45.00, 0.21),
            Line("Detergente Multiusos 5kg", 10, 12.50, 0.21),
        ]

    irpf_rate = 0.15 if case == "irpf" else 0.0
    global_discount = 0.05 if case == "descuentos" else 0.0

    bases = {}
    for l in lines:
        bases[l.vat_rate] = q(bases.get(l.vat_rate, 0) + l.net)
    global_discount_amount = q(sum(bases.values()) * global_discount)
    # Apply global discount proportionally for VAT calculation.
    taxable_by_rate = {}
    for rate, base in bases.items():
        share = base / sum(bases.values()) if sum(bases.values()) else 0
        taxable_by_rate[rate] = q(base - global_discount_amount * share)

    vat_by_rate = {rate: q(base * rate) for rate, base in taxable_by_rate.items()}
    subtotal = q(sum(bases.values()))
    taxable_base = q(sum(taxable_by_rate.values()))
    vat_total = q(sum(vat_by_rate.values()))
    irpf_amount = q(taxable_base * irpf_rate)
    total = q(taxable_base + vat_total - irpf_amount)

    anomaly = None
    if case == "math_error":
        # Deliberately corrupt one line amount.
        l = lines[0]
        l.declared_total = q(l.net + 7.50)
        anomaly = {"type": "line_math_error", "expected": l.net, "shown": l.declared_total}
    elif case == "wrong_total":
        anomaly = {"type": "wrong_invoice_total", "expected": total, "shown": q(total + 23.17)}
    elif case == "missing_field":
        anomaly = {"type": "missing_invoice_number", "expected": invoice_number(i)}
    elif case == "date_ambiguity":
        anomaly = {"type": "ambiguous_date_format", "shown": issue_date.strftime("%m/%d/%y")}

    return {
        "id": f"INVTEST-{i:04d}",
        "filename": f"invoice_{i:04d}.pdf",
        "case": case,
        "supplier_name": supplier[0],
        "supplier_tax_id": supplier[1],
        "customer_name": customer[0],
        "customer_tax_id": customer[1],
        "invoice_number": invoice_number(i),
        "issue_date": issue_date.isoformat(),
        "due_date": due_date.isoformat(),
        "currency": EURO,
        "lines": [asdict(l) | {"gross": l.gross, "discount_amount": l.discount, "net": l.net, "computed_total": l.net} for l in lines],
        "subtotal": subtotal,
        "discount_total": q(sum(l.discount for l in lines) + global_discount_amount),
        "global_discount_rate": global_discount,
        "global_discount_amount": global_discount_amount,
        "taxable_base": taxable_base,
        "vat_by_rate": {str(k): v for k, v in vat_by_rate.items()},
        "vat_total": vat_total,
        "irpf_rate": irpf_rate,
        "irpf_amount": irpf_amount,
        "total": total,
        "anomaly": anomaly,
        "difficulty": [],
    }


def draw_header(c, gt, style="standard"):
    if style == "boxed":
        c.setLineWidth(0.8)
        c.rect(35, 720, 525, 95)
        c.setFont("Helvetica-Bold", 15)
        c.drawString(48, 790, gt["supplier_name"])
        c.setFont("Helvetica", 8)
        c.drawString(48, 775, f"NIF: {gt['supplier_tax_id']}")
        c.drawString(48, 760, "C/ Mediterráneo 123 · Valencia")
        c.setFont("Helvetica-Bold", 12)
        c.drawRightString(548, 790, "FACTURA")
        c.setFont("Helvetica", 8)
        c.drawRightString(548, 774, f"Nº {gt['invoice_number']}")
        c.drawRightString(548, 758, f"Fecha emisión: {gt['issue_date'][8:10]}/{gt['issue_date'][5:7]}/{gt['issue_date'][:4]}")
        return 700

    c.setFont("Helvetica-Bold", 14)
    c.drawString(45, 790, gt["supplier_name"])
    c.setFont("Helvetica", 8.5)
    c.drawString(45, 775, f"NIF: {gt['supplier_tax_id']}")
    c.drawString(45, 762, "C/ Mediterráneo 123 · Valencia · España")
    c.setFont("Helvetica-Bold", 13)
    c.drawRightString(555, 790, "FACTURA")
    c.setFont("Helvetica", 8.5)
    c.drawRightString(555, 775, f"Nº {gt['invoice_number']}")
    c.drawRightString(555, 762, f"Fecha: {gt['issue_date'][8:10]}/{gt['issue_date'][5:7]}/{gt['issue_date'][:4]}")
    return 720


def draw_customer_box(c, gt, y):
    c.setLineWidth(0.5)
    c.setStrokeColor(colors.grey)
    c.rect(45, y - 62, 510, 52)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 8)
    c.drawString(55, y - 24, "CLIENTE / FACTURAR A")
    c.setFont("Helvetica", 8)
    c.drawString(55, y - 39, gt["customer_name"])
    c.drawString(55, y - 52, f"NIF: {gt['customer_tax_id']}")
    c.drawRightString(545, y - 39, "Condiciones: 30 días")
    return y - 78


def draw_lines_table(c, gt, y, boxed=False, no_grid=False):
    data = [["Descripción", "Cant.", "Precio", "Dto.", "IVA", "Importe"]]
    for l in gt["lines"]:
        desc = l["description"]
        shown_total = l.get("declared_total")
        if shown_total is None:
            shown_total = l["net"]
        data.append([
            desc,
            str(l["quantity"]),
            money(l["unit_price"], False),
            f'{l["discount_rate"]*100:.0f}%' if l["discount_rate"] else "",
            f'{l["vat_rate"]*100:.0f}%',
            money(shown_total, False),
        ])

    # Use platypus for natural wrapping in complex layouts.
    rows = []
    for r, row in enumerate(data):
        if r == 0:
            rows.append([Paragraph(f"<b>{x}</b>", CENTER if j else NORMAL) for j, x in enumerate(row)])
        else:
            rows.append([
                Paragraph(row[0], SMALL),
                Paragraph(row[1], CENTER),
                Paragraph(row[2], RIGHT),
                Paragraph(row[3], CENTER),
                Paragraph(row[4], CENTER),
                Paragraph(row[5], RIGHT),
            ])

    t = Table(rows, colWidths=[245, 45, 65, 45, 40, 70], repeatRows=1)
    commands = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
        ("BOTTOMPADDING", (0, 0), (-1, 0), 7),
        ("TOPPADDING", (0, 0), (-1, 0), 7),
    ]
    if not no_grid:
        commands.append(("GRID", (0, 0), (-1, -1), 0.45, colors.grey))
    else:
        commands += [
            ("LINEBELOW", (0, 0), (-1, 0), 0.7, colors.black),
            ("LINEBELOW", (0, -1), (-1, -1), 0.5, colors.grey),
        ]
    t.setStyle(TableStyle(commands))

    w, h = t.wrapOn(c, 510, 400)
    t.drawOn(c, 45, y - h)
    return y - h - 18


def draw_totals(c, gt, y, boxed=False):
    if gt["case"] == "iva_mixto":
        summary = []
        for rate, amount in sorted(gt["vat_by_rate"].items()):
            # rate is string
            summary.append((f"Base IVA {float(rate)*100:.0f}%", amount))
            summary.append((f"IVA {float(rate)*100:.0f}%", q(amount * float(rate))))
    else:
        summary = [
            ("Base imponible", gt["taxable_base"]),
            ("IVA", gt["vat_total"]),
        ]
        if gt["irpf_amount"]:
            summary.append((f"Retención IRPF -{gt['irpf_rate']*100:.0f}%", -gt["irpf_amount"]))
        if gt["global_discount_amount"]:
            summary.insert(0, ("Dto. pronto pago", -gt["global_discount_amount"]))

    x = 330
    width = 225
    height = 20 * (len(summary) + 1)
    if boxed:
        c.setLineWidth(0.8)
        c.rect(x, y - height, width, height)

    c.setFont("Helvetica", 8.5)
    yy = y - 18
    for label, value in summary:
        c.drawString(x + 10, yy, label)
        c.drawRightString(x + width - 10, yy, money(value))
        yy -= 18

    shown_total = gt["total"]
    if gt["case"] == "wrong_total":
        shown_total = q(shown_total + 23.17)
    c.setFont("Helvetica-Bold", 10.5)
    c.drawString(x + 10, yy, "TOTAL A PAGAR")
    c.drawRightString(x + width - 10, yy, money(shown_total))
    return yy - 28


def render_invoice(gt, path: Path, rng: random.Random):
    c = canvas.Canvas(str(path), pagesize=A4)
    case = gt["case"]

    boxed = case in {"boxed", "marca_comercial", "ambiguous_labels"}
    no_grid = case in {"sin_tabla", "multi_column"}

    y = draw_header(c, gt, "boxed" if boxed else "standard")

    if case == "marca_comercial":
        c.setFont("Helvetica-Bold", 16)
        c.drawString(45, y, "MediterraFood")
        c.setFont("Helvetica", 8)
        c.drawString(45, y - 13, "Distribución de alimentación premium")
        c.drawString(45, y - 28, f"Razón social: {gt['supplier_name']} · NIF: {gt['supplier_tax_id']}")
        y -= 50

    if case == "ambiguous_labels":
        c.setFont("Helvetica", 8)
        c.drawString(45, y, f"Documento: {gt['invoice_number']}")
        c.drawString(45, y - 14, f"Emitido el {date_fmt(date.fromisoformat(gt['issue_date']), 'long')}")
        c.drawString(45, y - 28, f"Vencimiento: {date_fmt(date.fromisoformat(gt['due_date']), 'slash')}")
        y -= 48
    elif case == "date_ambiguity":
        c.setFont("Helvetica", 8)
        d = date.fromisoformat(gt["issue_date"])
        c.drawString(45, y, f"Fecha documento: {d.strftime('%m/%d/%y')}")
        y -= 28

    y = draw_customer_box(c, gt, y)

    if case == "multi_column":
        # Deliberately place an information block beside the table.
        c.setFont("Helvetica-Bold", 8)
        c.drawString(45, y, "CONCEPTO")
        c.drawString(360, y, "CONDICIONES")
        c.setFont("Helvetica", 8)
        c.drawString(45, y - 14, "Servicios y suministros")
        c.drawString(360, y - 14, "Pago por transferencia")
        c.drawString(360, y - 28, f"Vencimiento: {gt['due_date']}")
        y -= 50

    y = draw_lines_table(c, gt, y, boxed=boxed, no_grid=no_grid)

    if case == "sin_tabla":
        # Overlay a cleaner plain-text rendering of line items to emulate fixed-width documents.
        c.setFont("Courier", 8)
        yy = y + 45
        for l in gt["lines"]:
            c.drawString(45, yy, f"{l['description'][:43]:43} {l['quantity']:>5} {l['unit_price']:>9.2f} {l['net']:>10.2f}")
            yy -= 12

    y = draw_totals(c, gt, y, boxed=boxed)

    c.setFont("Helvetica", 7)
    c.setFillColor(colors.grey)
    footer = "Documento de prueba — datos sintéticos — Invoice Audit Benchmark V2"
    c.drawCentredString(PAGE_W / 2, 25, footer)

    if case == "missing_field":
        # Cover the invoice number visually to create a missing-field case.
        c.setFillColor(colors.white)
        c.rect(440, 748, 120, 35, fill=1, stroke=0)
        c.setFillColor(colors.black)
        c.setFont("Helvetica", 7)
        c.drawString(440, 744, "Referencia interna: --")
    c.save()


def write_readme(out: Path):
    text = """# Invoice Audit Benchmark V2

Este benchmark genera facturas **sintéticas**, por lo que la verdad esperada se conoce exactamente.

## Estructura

- `invoices/`: PDFs generados.
- `ground_truth.json`: valores esperados de cada factura.
- `manifest.json`: metadatos de casos, layouts y anomalías.
- `invoice_benchmark_v2.py`: generador.

## Qué mide

1. Extracción de cabecera.
2. Extracción de line items.
3. Normalización de fechas y cantidades.
4. Cálculo de IVA.
5. Descuentos.
6. IRPF.
7. Abonos/negativos.
8. Detección de errores matemáticos.
9. Detección de total incorrecto.
10. Campos ausentes.
11. Layouts con/sin bordes.
12. Recuadros y bloques de información.
13. Descripciones largas.
14. Etiquetas ambiguas.

## Benchmark recomendado

No midas solo "invoice extracted correctly".

Mide por campo:

- supplier_name
- supplier_tax_id
- customer_name
- invoice_number
- issue_date
- due_date
- currency
- line descriptions
- quantity
- unit price
- VAT rate
- subtotal
- discount
- taxable base
- VAT
- IRPF
- total

Y por anomalías:

- true positives
- false positives
- false negatives
- precision
- recall
- F1

## Importante

Este benchmark no demuestra rendimiento en facturas reales. Sirve como **regression test** porque tiene ground truth exacta.

La siguiente etapa debe usar un corpus separado de facturas reales y anonimizadas.
"""
    (out / "README.md").write_text(text, encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=100)
    ap.add_argument("--seed", type=int, default=20260906)
    ap.add_argument("--out", default="benchmark")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    out = Path(args.out)
    invoices = out / "invoices"
    invoices.mkdir(parents=True, exist_ok=True)

    ground_truth = []
    for i in range(1, args.count + 1):
        gt = make_case(i, rng)

        difficulty = []
        if gt["case"] in {"boxed", "marca_comercial", "ambiguous_labels"}:
            difficulty.append("boxed_layout")
        if gt["case"] in {"sin_tabla", "multi_column"}:
            difficulty.append("layout_without_grid")
        if any(len(l["description"]) > 80 for l in gt["lines"]):
            difficulty.append("long_description")
        if len(gt["lines"]) >= 4:
            difficulty.append("multiple_line_items")
        if len(gt["vat_by_rate"]) > 1:
            difficulty.append("mixed_vat")
        if gt["irpf_amount"]:
            difficulty.append("withholding_irpf")
        if gt["discount_total"]:
            difficulty.append("discounts")
        if any(l["quantity"] < 0 for l in gt["lines"]):
            difficulty.append("negative_credit_note")
        if gt["anomaly"]:
            difficulty.append("intentional_anomaly")
        gt["difficulty"] = difficulty

        render_invoice(gt, invoices / gt["filename"], rng)
        ground_truth.append(gt)

    (out / "ground_truth.json").write_text(
        json.dumps(ground_truth, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    manifest = {
        "benchmark_version": "2.0",
        "seed": args.seed,
        "count": args.count,
        "synthetic": True,
        "cases": sorted({x["case"] for x in ground_truth}),
        "anomalies": sum(1 for x in ground_truth if x["anomaly"]),
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    write_readme(out)

    print(f"Generated {args.count} invoices in {out.resolve()}")
    print(f"Ground truth: {(out / 'ground_truth.json').resolve()}")


if __name__ == "__main__":
    main()
