"""RevisaFac: revisión asistida de facturas de proveedores."""

import hashlib
import json
import re

import pandas as pd
import streamlit as st

from detection import build_grouping_diagnostics, run_all_checks
from extraction import MAX_PDF_SIZE_BYTES, parse_invoice
from models import LineItem
from reports import build_excel_report, build_pdf_report


MAX_UPLOAD_BYTES = MAX_PDF_SIZE_BYTES


def _signature(invoices: list) -> str:
    """Stable fingerprint so edits cannot leave an old analysis/report visible."""
    payload = []
    for inv in invoices:
        payload.append({
            "source_file": inv.source_file,
            "supplier": inv.supplier,
            "invoice_number": inv.invoice_number,
            "invoice_date": inv.invoice_date,
            "currency": inv.currency,
            "grand_total": inv.grand_total,
            "line_items": [
                [it.description, it.quantity, it.unit_price, it.total]
                for it in (inv.line_items or [])
            ],
        })
    data = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _safe_filename(value: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", (value or "cliente")).strip("_")
    return (name or "cliente")[:60]


def _unique_source_name(filename: str, invoices: list) -> str:
    """Keep distinct PDFs traceable even when they share the same filename."""
    existing = {str(item.source_file).casefold() for item in invoices}
    if filename.casefold() not in existing:
        return filename
    stem, dot, suffix = filename.rpartition(".")
    if not dot:
        stem, suffix = filename, ""
    index = 2
    while True:
        candidate = f"{stem} ({index})" + (f".{suffix}" if suffix else "")
        if candidate.casefold() not in existing:
            return candidate
        index += 1


st.set_page_config(page_title="RevisaFac | Facturas de proveedores", layout="wide")
st.title("RevisaFac · Revisión de facturas de proveedores")
st.caption(
    "Revisión asistida: señala coincidencias y diferencias para comprobarlas contra el documento original. "
    "No acredita un doble pago ni calcula dinero recuperado."
)

with st.sidebar:
    st.header("Cliente")
    client_name = st.text_input("Nombre de la empresa", value="")
    st.markdown("---")
    st.markdown(
        "**Flujo**\n\n"
        "1. Sube PDF de una sola empresa.\n"
        "2. Revisa y corrige proveedor, número, fecha, moneda, total y líneas.\n"
        "3. Comprueba los grupos y ejecuta las reglas.\n"
        "4. Descarga el informe y verifica cada hallazgo con el original.\n\n"
        "La extracción usa reglas y OCR opcional. No sustituye una revisión contable o fiscal."
    )
    st.warning(
        "Uso local controlado únicamente. Esta app no incorpora inicio de sesión ni controles de acceso "
        "para alojarla públicamente. No subas facturas reales a un servidor no revisado."
    )

if "invoices" not in st.session_state:
    st.session_state.invoices = []
if "processed_keys" not in st.session_state:
    st.session_state.processed_keys = set()
if "anomalies" not in st.session_state:
    st.session_state.anomalies = None
if "analysis_signature" not in st.session_state:
    st.session_state.analysis_signature = None
if "uploader_epoch" not in st.session_state:
    st.session_state.uploader_epoch = 0

uploaded_files = st.file_uploader(
    "Sube facturas PDF de una misma empresa",
    type=["pdf"],
    accept_multiple_files=True,
    help="Máximo 30 MB y 100 páginas por PDF. Para OCR, máximo 30 páginas.",
    key=f"pdf_uploader_{st.session_state.uploader_epoch}",
)

col_a, col_b = st.columns(2)
with col_a:
    process_clicked = st.button("Procesar facturas", type="primary", disabled=not uploaded_files)
with col_b:
    if st.button("Limpiar sesión"):
        st.session_state.invoices = []
        st.session_state.processed_keys = set()
        st.session_state.anomalies = None
        st.session_state.analysis_signature = None
        st.session_state.uploader_epoch += 1
        st.rerun()

if process_clicked and uploaded_files:
    progress = st.progress(0.0, text="Procesando PDFs...")
    new_invoices = []
    errors = []
    upload_occurrences = {}
    for i, uploaded in enumerate(uploaded_files):
        if uploaded.size > MAX_UPLOAD_BYTES:
            errors.append(f"{uploaded.name}: supera el límite de 30 MB.")
        else:
            file_bytes = uploaded.getvalue()
            content_hash = hashlib.sha256(file_bytes).hexdigest()
            base_key = (content_hash, uploaded.name.casefold())
            occurrence = upload_occurrences.get(base_key, 0)
            upload_occurrences[base_key] = occurrence + 1
            upload_key = (*base_key, occurrence)
            if upload_key not in st.session_state.processed_keys:
                try:
                    source_name = _unique_source_name(uploaded.name, st.session_state.invoices + new_invoices)
                    invoice = parse_invoice(source_name, file_bytes)
                    new_invoices.append(invoice)
                    st.session_state.processed_keys.add(upload_key)
                except Exception as exc:
                    errors.append(f"{uploaded.name}: {exc}")
        progress.progress((i + 1) / len(uploaded_files), text=f"Procesado {uploaded.name}...")
    progress.empty()
    st.session_state.invoices.extend(new_invoices)
    if new_invoices:
        st.success(f"{len(new_invoices)} PDF nuevo(s). Total de la sesión: {len(st.session_state.invoices)}.")
    if errors:
        for error in errors:
            st.error(error)
    if not new_invoices and not errors:
        st.info("No hay documentos nuevos: ya se habían procesado esos archivos con el mismo nombre en esta sesión.")

invoices = st.session_state.invoices

if invoices:
    st.markdown("### 1. Revisa y corrige los datos extraídos")
    for index, inv in enumerate(invoices):
        with st.expander(
            f"📄 {inv.source_file} — {inv.supplier or '(proveedor por revisar)'}",
            expanded=bool(inv.warnings),
        ):
            c1, c2, c3, c4, c5 = st.columns([2, 1.5, 1.2, 0.8, 1.2])
            inv.supplier = c1.text_input("Proveedor", value=inv.supplier or "", key=f"sup_{index}")
            inv.invoice_number = c2.text_input("Nº factura", value=inv.invoice_number or "", key=f"num_{index}")
            inv.invoice_date = c3.text_input("Fecha factura", value=inv.invoice_date or "", key=f"date_{index}")
            inv.currency = c4.text_input("Moneda (ISO)", value=inv.currency or "", key=f"currency_{index}").strip().upper()
            if inv.currency and not re.fullmatch(r"[A-Z]{3}", inv.currency):
                st.error("Introduce un código de moneda de tres letras, por ejemplo EUR.")
                inv.currency = ""
            total_value = c5.number_input(
                "Total factura", value=float(inv.grand_total or 0.0), step=0.01, format="%.2f", key=f"tot_{index}"
            )
            inv.grand_total = total_value if total_value != 0 else None

            if inv.warnings:
                st.warning(" / ".join(inv.warnings))
            st.caption(f"Extracción: {inv.extraction_method}. Verifica siempre los campos con el PDF original.")

            line_columns = ["Descripción", "Cantidad", "Precio unitario", "Total"]
            frame = pd.DataFrame([
                {"Descripción": item.description, "Cantidad": item.quantity,
                 "Precio unitario": item.unit_price, "Total": item.total}
                for item in inv.line_items
            ], columns=line_columns)
            st.caption("Edita las líneas o añádelas manualmente si la extracción no las encontró.")
            edited = st.data_editor(frame, num_rows="dynamic", key=f"editor_{index}", use_container_width=True)
            inv.line_items = [
                LineItem(
                    description=str(row["Descripción"]),
                    quantity=float(row["Cantidad"]) if pd.notna(row["Cantidad"]) else None,
                    unit_price=float(row["Precio unitario"]) if pd.notna(row["Precio unitario"]) else None,
                    total=float(row["Total"]) if pd.notna(row["Total"]) else None,
                )
                for _, row in edited.iterrows()
                if pd.notna(row["Descripción"]) and str(row["Descripción"]).strip()
            ]

    st.markdown("### 2. Diagnóstico de comparabilidad")
    st.caption(
        "Los cambios de precio se comparan con la mediana de otras facturas del lote; "
        "no se normalizan unidades, descuentos ni condiciones contractuales."
    )
    with st.expander("Ver diagnóstico", expanded=False):
        diag = build_grouping_diagnostics(invoices)
        if diag["invoices_missing_date"]:
            st.warning("Fechas sin detectar: " + ", ".join(diag["invoices_missing_date"]) + ". Corrígelas para que el informe sea rastreable.")
        if diag.get("invoices_missing_currency"):
            st.warning("Moneda sin indicar: " + ", ".join(diag["invoices_missing_currency"]) + ". No se comparan precios de esas facturas.")
        variants = {key: values for key, values in diag["supplier_variants"].items() if len(values) > 1}
        if variants:
            st.info("Revisa estas variantes de proveedor por si son la misma empresa escrita de forma distinta:")
            for values in variants.values():
                st.write(" · ".join(values))

        groups = [group for group in diag["product_groups"] if group["size"] > 1]
        if not groups:
            st.info("No hay productos similares suficientes para comparar precios en este lote.")
        for group in groups:
            st.write(f"**{group['supplier']}** · {group['currency']} · {group['size']} líneas agrupadas")
            st.dataframe(pd.DataFrame(group["entries"]), use_container_width=True, hide_index=True)

    st.markdown("### 3. Ejecuta las reglas")
    run_clicked = st.button("Analizar facturas", type="primary")
    current_signature = _signature(invoices)
    if run_clicked:
        st.session_state.anomalies = run_all_checks(invoices)
        st.session_state.analysis_signature = current_signature

    analysis_is_current = (
        st.session_state.anomalies is not None
        and st.session_state.analysis_signature == current_signature
    )
    if not analysis_is_current:
        if st.session_state.anomalies is not None:
            st.info("Los datos han cambiado desde el último análisis. Vuelve a ejecutar las reglas para actualizar resultados e informes.")
        else:
            st.info("Revisa los datos y pulsa «Analizar facturas» para generar resultados e informes.")
    else:
        anomalies = st.session_state.anomalies
        calculated = [item for item in anomalies if item.confidence == "calculated"]
        review = [item for item in anomalies if item.confidence != "calculated"]
        st.caption("Los hallazgos son señales del lote; no equivalen a sobrecargos confirmados ni a dinero recuperable.")
        m1, m2 = st.columns(2)
        m1.metric("Diferencias aritméticas calculadas", len(calculated))
        m2.metric("Coincidencias o variaciones por revisar", len(review))

        if anomalies:
            st.dataframe(pd.DataFrame([{
                "Estado": "Diferencia calculada; revisar original" if item.confidence == "calculated" else "Candidato a revisión",
                "Prioridad": item.severity.upper(),
                "Categoría": item.category,
                "Proveedor": item.supplier,
                "Descripción": item.description,
                "Detalle": item.detail,
                "Importe asociado (no ahorro)": item.estimated_impact,
                "Documentos": ", ".join(item.source_files or []),
            } for item in anomalies]), use_container_width=True, hide_index=True)
        else:
            st.success("No se detectaron candidatos con las reglas actuales. Esto no certifica que las facturas estén libres de errores.")

        st.markdown("### 4. Descargar el informe")
        pdf_bytes = build_pdf_report(client_name or "Cliente", invoices, anomalies)
        excel_bytes = build_excel_report(client_name or "Cliente", invoices, anomalies)
        safe_name = _safe_filename(client_name)
        c1, c2 = st.columns(2)
        c1.download_button(
            "📄 Descargar informe PDF", data=pdf_bytes,
            file_name=f"revisafac_{safe_name}.pdf", mime="application/pdf",
        )
        c2.download_button(
            "📊 Descargar detalle Excel", data=excel_bytes,
            file_name=f"revisafac_{safe_name}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
else:
    st.info("Sube facturas de la misma empresa. Para comparar precios necesitas al menos tres facturas distintas del mismo proveedor, moneda y producto similar.")
