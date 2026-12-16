"""
Detection engine - deterministic rules, no LLM.

Detecta:
- subidas de precio por producto/proveedor
- posibles facturas duplicadas (con nivel de confianza explícito)
- inconsistencias aritméticas en líneas
- líneas potencialmente duplicadas dentro de una factura

Cada Anomaly distingue una diferencia aritmética calculada de una señal
que requiere revisión. Ninguna regla demuestra por sí sola un doble pago,
una infracción ni dinero recuperable.
"""

import math
import re
import statistics
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Optional


PRICE_CHANGE_THRESHOLD = 0.10  # Consistente con el alcance documentado; todo cambio requiere revisión humana.
SIMILARITY_THRESHOLD = 0.82  # Conservador para reducir agrupaciones falsas.

# Tolerancia fija en la moneda de la factura para absorber redondeos.
ARITHMETIC_TOLERANCE = 0.05

# Descuentos comerciales habituales (fraccion, no %) que pueden explicar que
# el total de una linea sea menor que cantidad x precio unitario SIN que
# haya ningun error. Si la diferencia observada coincide con uno de estos
# dentro de un margen pequeno, se trata como "requiere revision" (posible
# descuento no reflejado explicitamente) en vez de "confirmado".
COMMON_DISCOUNT_FRACTIONS = [0.05, 0.10, 0.15, 0.20, 0.25, 0.50]
DISCOUNT_MATCH_TOLERANCE = 0.005  # +/- 0.5 puntos porcentuales


@dataclass
class Anomaly:
    severity: str
    category: str
    supplier: str
    description: str
    detail: str
    # Signal value for review only; never a promise of savings or recovery.
    estimated_impact: Optional[float] = None
    source_files: Optional[list] = None
    confidence: str = "review"   # "calculated" | "review"; no significa ahorro recuperable.
    currency: Optional[str] = None


def _norm(s: str) -> str:
    if not s:
        return ""
    s = str(s)
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    s = s.lower()
    s = re.sub(r"(?<=\d)(?=[a-zA-Z])", " ", s)
    s = re.sub(r"(?<=[a-zA-Z])(?=\d)", " ", s)
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return " ".join(s.split())


def _similar(a: str, b: str) -> float:
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    return SequenceMatcher(None, na, nb).ratio()


def _safe_float(value):
    if value is None:
        return None
    try:
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def _positive(value) -> bool:
    value = _safe_float(value)
    return value is not None and value > 0


def _matches_common_discount(expected: float, total: float) -> Optional[float]:
    """
    Si `total` es coherente con aplicar un descuento comercial habitual sobre
    `expected` (qty x precio unitario), devuelve la fraccion de descuento
    (p.ej. 0.10 para un 10%). Devuelve None si no hay ningun descuento
    habitual que lo explique (o si total > expected, que no es un patron
    de descuento sino de sobrecoste, y por tanto sigue siendo una
    inconsistencia confirmada).
    """
    if not expected:
        return None
    if total >= expected:
        return None  # solo los descuentos (total menor) siguen este patron
    implied_fraction = 1 - (total / expected)
    for pct in COMMON_DISCOUNT_FRACTIONS:
        if abs(implied_fraction - pct) <= DISCOUNT_MATCH_TOLERANCE:
            return pct
    return None


def check_arithmetic(invoices: list) -> list:
    anomalies = []
    for inv in invoices:
        for item in (inv.line_items or []):
            qty = _safe_float(item.quantity)
            unit_price = _safe_float(item.unit_price)
            total = _safe_float(item.total)
            if qty is None or unit_price is None or total is None:
                continue
            expected = round(qty * unit_price, 2)
            difference = round(total - expected, 2)
            if abs(difference) <= ARITHMETIC_TOLERANCE:
                continue

            discount_pct = _matches_common_discount(expected, total)
            currency = (inv.currency or "moneda no especificada").strip().upper()
            if discount_pct is not None:
                anomalies.append(Anomaly(
                    severity="low",
                    category="arithmetic",
                    supplier=inv.supplier or inv.source_file,
                    description=f"Posible descuento no confirmado en '{item.description}'",
                    detail=(f"{qty:g} x {unit_price:.2f} {currency} = {expected:.2f} {currency}, pero la factura dice "
                            f"{total:.2f} {currency} (diferencia: {difference:+.2f} {currency}). Esto es compatible con "
                            f"un descuento de línea del {discount_pct*100:.0f}% no indicado explícitamente "
                            f"como tal - verificar con el proveedor antes de reclamar."),
                    estimated_impact=None,
                    source_files=[inv.source_file],
                    confidence="review",
                    currency=inv.currency,
                ))
            else:
                anomalies.append(Anomaly(
                    severity="medium",
                    category="arithmetic",
                    supplier=inv.supplier or inv.source_file,
                    description=f"Inconsistencia aritmética en '{item.description}'",
                    detail=(f"{qty:g} x {unit_price:.2f} {currency} = {expected:.2f} {currency}, pero la factura dice "
                            f"{total:.2f} {currency} (diferencia: {difference:+.2f} {currency}). "
                            "Comprueba descuentos, IVA y el documento original antes de concluir que hay un error."),
                    estimated_impact=round(abs(difference), 2),
                    source_files=[inv.source_file],
                    confidence="calculated",
                    currency=inv.currency,
                ))
    return anomalies


def check_duplicate_invoices(invoices: list) -> list:
    anomalies = []
    by_number = {}
    by_amount = {}

    for inv in invoices:
        supplier = _norm(inv.supplier)
        if not supplier:
            continue
        number = _norm(inv.invoice_number)
        total = _safe_float(inv.grand_total)
        currency = (inv.currency or "").strip().upper()
        if number:
            by_number.setdefault((supplier, number, currency), []).append((inv, total))
        # An amount-only match is weak and only meaningful if currency is known.
        if _positive(total) and currency:
            by_amount.setdefault((supplier, currency, round(total, 2)), []).append((inv, number))

    exact_number_files = set()
    for (_, number, _), rows in by_number.items():
        unique_rows = list({id(inv): (inv, total) for inv, total in rows}.values())
        files = list(dict.fromkeys(inv.source_file for inv, _ in unique_rows))
        if len(files) < 2:
            continue
        exact_number_files.update(files)
        totals = {round(total, 2) for _, total in unique_rows if total is not None}
        if len(totals) <= 1:
            description = f"Posible factura duplicada: número {number}"
        else:
            description = f"Número de factura repetido con importes distintos: {number}"
        anomalies.append(Anomaly(
            severity="high" if len(totals) <= 1 else "medium",
            category="duplicate_invoice",
            supplier=unique_rows[0][0].supplier or "desconocido",
            description=description,
            detail=("El mismo proveedor y número de factura aparecen en varios archivos. "
                    "Confirma que no sean copias, rectificativas o series distintas y comprueba "
                    "el registro de pagos antes de tratarlo como un doble pago."),
            estimated_impact=None,
            source_files=files,
            confidence="review",
            currency=unique_rows[0][0].currency,
        ))

    for (_, currency, total), rows in by_amount.items():
        unique_rows = list({id(inv): (inv, number) for inv, number in rows}.values())
        candidates = [(inv, number) for inv, number in unique_rows if inv.source_file not in exact_number_files]
        files = list(dict.fromkeys(inv.source_file for inv, _ in candidates))
        if len(files) < 2:
            continue
        anomalies.append(Anomaly(
            severity="medium",
            category="duplicate_invoice",
            supplier=candidates[0][0].supplier or "desconocido",
            description=f"Posible coincidencia por importe ({total:.2f} {currency})",
            detail=("El proveedor y el importe coinciden, pero esto puede corresponder a una cuota "
                    "o compra recurrente legítima. Revisa número, fecha y registro de pagos."),
            estimated_impact=None,
            source_files=files,
            confidence="review",
            currency=currency,
        ))

    return anomalies


def check_price_drift(invoices: list) -> list:
    """
    Compara cada factura contra el precio TIPICO (mediana) de ese producto
    para ese proveedor, en vez de comparar solo la primera factura del
    grupo contra la ultima cronologicamente.

    Por que: comparar primera-vs-ultima solo detecta un cambio de
    tendencia sostenido, pero se le escapa un pico puntual en una sola
    factura que luego vuelve al precio normal (el patron mas tipico de
    un error o cargo indebido aislado). Usar la mediana como referencia
    detecta ambos casos: un pico aislado se compara contra la mediana
    (que sigue reflejando el precio habitual) y un cambio sostenido
    tambien se detecta en cuanto supera a la mayoria historica.

    Requiere al menos 3 facturas distintas, del mismo proveedor, moneda y
    producto aproximado. Se compara cada factura con la mediana de las
    otras facturas. No normaliza unidades, descuentos ni condiciones.
    """
    anomalies = []
    by_supplier = {}
    for inv in invoices:
        supplier_key = _norm(inv.supplier)
        currency = (inv.currency or "").strip().upper()
        if not supplier_key or not currency:
            continue
        by_supplier.setdefault((supplier_key, currency), []).append(inv)

    for (supplier_key, currency), inv_list in by_supplier.items():
        entries = []
        for inv in inv_list:
            for item in (inv.line_items or []):
                unit_price = _safe_float(item.unit_price)
                if unit_price is not None and unit_price > 0 and item.description:
                    entries.append((inv, item))
        if len({id(inv) for inv, _ in entries}) < 3:
            continue

        grouped = []
        used = [False] * len(entries)
        for i in range(len(entries)):
            if used[i]:
                continue
            group = [entries[i]]
            used[i] = True
            for j in range(i + 1, len(entries)):
                if used[j]:
                    continue
                if _similar(entries[i][1].description, entries[j][1].description) >= SIMILARITY_THRESHOLD:
                    group.append(entries[j])
                    used[j] = True
            if len({id(inv) for inv, _ in group}) >= 3:
                grouped.append(group)

        for group in grouped:
            # One observation per invoice prevents repeated lines in a single
            # PDF from satisfying the minimum sample size.
            by_invoice = {}
            for inv, item in group:
                by_invoice.setdefault(id(inv), (inv, []))[1].append((_safe_float(item.unit_price), item))
            observations = []
            for inv, values in by_invoice.values():
                valid_prices = [price for price, _ in values if price is not None and price > 0]
                if valid_prices:
                    observations.append((inv, statistics.median(valid_prices), values))
            if len(observations) < 3:
                continue

            for inv, price, values in observations:
                other_prices = [other_price for other_inv, other_price, _ in observations if other_inv is not inv]
                baseline = statistics.median(other_prices)
                if baseline <= 0:
                    continue
                item = next((it for p, it in values if p is not None and p == price), values[0][1])
                change = (price - baseline) / baseline
                if change < PRICE_CHANGE_THRESHOLD:
                    continue  # solo nos interesan subidas por encima del habitual

                difference_per_unit = round(price - baseline, 2)
                qty = _safe_float(item.quantity)
                if qty is not None and qty > 0:
                    impact = round(difference_per_unit * qty, 2)
                    impact_text = f"Diferencia calculada para {qty:g} unidades: {impact:.2f} {currency}"
                else:
                    impact = None
                    impact_text = f"Diferencia unitaria: {difference_per_unit:.2f} {currency} (cantidad no disponible)"

                severity = "high" if change >= 0.20 else "medium"
                anomalies.append(Anomaly(
                    severity=severity,
                    category="price_increase",
                    supplier=inv.supplier or "desconocido",
                    description=f"Precio por encima de lo habitual en '{item.description}': +{change*100:.1f}%",
                    detail=(f"Referencia: mediana de {len(other_prices)} otras facturas: {baseline:.2f} {currency}; "
                            f"esta factura ({inv.source_file}) indica {price:.2f} {currency}. {impact_text}. "
                            "Verifica que sean el mismo producto, unidad, descuento y condiciones."),
                    estimated_impact=impact,
                    source_files=[inv.source_file],
                    confidence="review",
                    currency=currency,
                ))
    return anomalies


def check_duplicate_lines(invoices: list) -> list:
    anomalies = []
    for inv in invoices:
        items = inv.line_items or []
        for i in range(len(items)):
            a = items[i]
            if not a.description:
                continue
            for j in range(i + 1, len(items)):
                b = items[j]
                if not b.description:
                    continue
                if _similar(a.description, b.description) < SIMILARITY_THRESHOLD:
                    continue
                a_qty, b_qty = _safe_float(a.quantity), _safe_float(b.quantity)
                a_price, b_price = _safe_float(a.unit_price), _safe_float(b.unit_price)
                same_qty = a_qty is not None and b_qty is not None and abs(a_qty - b_qty) < 0.0001
                same_price = a_price is not None and b_price is not None and abs(a_price - b_price) <= 0.01
                if not (same_qty and same_price):
                    continue
                anomalies.append(Anomaly(
                    severity="medium",
                    category="duplicate_line",
                    supplier=inv.supplier or inv.source_file,
                    description=f"Posibles líneas duplicadas: '{a.description}'",
                    detail=(f"Las líneas {i+1} y {j+1} de {inv.source_file} tienen descripción, cantidad "
                            f"y precio unitario coincidentes. Puede ser una entrega parcial legítima - verificar."),
                    estimated_impact=None,
                    source_files=[inv.source_file],
                    confidence="review",
                    currency=inv.currency,
                ))
    return anomalies


def build_grouping_diagnostics(invoices: list) -> dict:
    """
    No genera anomalías - solo visibilidad para depurar con datos reales:
      - variantes de texto de proveedor que cayeron en el mismo grupo
        normalizado (o que deberían haber caído junto y no lo hicieron).
      - facturas sin fecha detectada (afecta al orden que decide qué
        precio es 'antiguo' y cuál 'nuevo').
      - grupos de producto similar formados, con fecha y precio usados.
    """
    supplier_variants = {}
    for inv in invoices:
        key = _norm(inv.supplier)
        supplier_variants.setdefault(key, set()).add(inv.supplier or "(vacío)")

    invoices_missing_date = [inv.source_file for inv in invoices if not (inv.invoice_date or "").strip()]
    invoices_missing_currency = [inv.source_file for inv in invoices if not (inv.currency or "").strip()]

    by_supplier = {}
    for inv in invoices:
        supplier_key = _norm(inv.supplier)
        if not supplier_key:
            continue
        currency = (inv.currency or "").strip().upper()
        by_supplier.setdefault((supplier_key, currency), []).append(inv)

    product_groups = []
    for (supplier_key, currency), inv_list in by_supplier.items():
        entries = []
        for inv in inv_list:
            for item in (inv.line_items or []):
                unit_price = _safe_float(item.unit_price)
                if unit_price is not None and unit_price > 0 and item.description:
                    entries.append((inv, item))

        used = [False] * len(entries)
        for i in range(len(entries)):
            if used[i]:
                continue
            group = [entries[i]]
            used[i] = True
            for j in range(i + 1, len(entries)):
                if used[j]:
                    continue
                if _similar(entries[i][1].description, entries[j][1].description) >= SIMILARITY_THRESHOLD:
                    group.append(entries[j])
                    used[j] = True

            ordered = sorted(group, key=lambda pair: (str(pair[0].invoice_date or ""), str(pair[0].source_file or "")))
            product_groups.append({
                "supplier": inv_list[0].supplier or supplier_key,
                "currency": currency or "(sin moneda)",
                "size": len(group),
                "entries": [
                    {"file": inv.source_file, "date": inv.invoice_date or "(sin fecha)",
                     "description": it.description, "unit_price": it.unit_price, "quantity": it.quantity}
                    for inv, it in ordered
                ],
            })

    return {
        "supplier_variants": supplier_variants,
        "invoices_missing_date": invoices_missing_date,
        "invoices_missing_currency": invoices_missing_currency,
        "product_groups": sorted(product_groups, key=lambda g: -g["size"]),
    }


def run_all_checks(invoices: list) -> list:
    anomalies = []
    anomalies += check_price_drift(invoices)
    anomalies += check_duplicate_invoices(invoices)
    anomalies += check_arithmetic(invoices)
    anomalies += check_duplicate_lines(invoices)

    severity_rank = {"high": 0, "medium": 1, "low": 2}
    anomalies.sort(key=lambda a: (severity_rank.get(a.severity, 3), -(a.estimated_impact or 0)))
    return anomalies
