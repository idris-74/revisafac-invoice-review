# RevisaFac: assisted review of supplier invoices

A local Streamlit tool that helps a person review a batch of supplier invoices. It extracts the main fields from PDFs, lets the reviewer correct them, flags items worth a second look, and exports a PDF and Excel report.

**Status: MVP for controlled local use, built as a learning project. Not a production or compliance product.** The rules produce *review candidates*. They do not prove a tax error, a double payment or recoverable money.

## What it checks

- Unit prices at least 10% above the median of similar invoices from the same supplier and currency (needs three distinct invoices).
- Repeated invoice numbers per supplier, and matching supplier, amount and currency combinations.
- Quantity × unit price versus the stated line total.
- Near-duplicate lines inside one invoice.

Text and tables are read with `pdfplumber`. Scanned PDFs use local OCR (Tesseract).

## Synthetic benchmark generator

`benchmark_generator/invoice_benchmark_v2.py` creates fake invoices with exact ground truth, so extraction and anomaly detection can be scored objectively (precision, recall, F1 per field). It covers 14 invoice types, bordered and grid-less layouts, mixed VAT, IRPF withholding, discounts, credit notes, and deliberate errors (wrong line, wrong total, missing field, ambiguous date). All suppliers, customers and tax IDs are fictional.

```bash
pip install reportlab
python benchmark_generator/invoice_benchmark_v2.py --count 100 --seed 20260906 --out benchmark
```

This benchmark does not show performance on real invoices. It is a regression test.

## Run the app

Requirements: Python 3.10+, Tesseract (Spanish and English data) and Poppler for OCR.

```bash
cd app
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

## Limits and data handling

- Extraction quality depends on the PDF. Always check fields against the original.
- A price increase is not an overcharge, and a repeated amount is not proof of double payment. Discounts, units, VAT and contract terms can explain differences.
- Invoices are processed in the Streamlit session; the code does not store them in a database or send them to an external API.
- No authentication, per-client permissions, access audit or certified deletion. Do not expose it to the internet.
- Use synthetic data for demos. Never commit real invoices to this repository (`facturas_reales/` is git-ignored).
- It does not issue invoices or generate Facturae/UBL, and it is not a VERI*FACTU solution.

The report supports an operational review and does not replace tax, accounting or legal advice.
