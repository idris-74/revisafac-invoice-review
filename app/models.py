"""
Data models for the Invoice Audit tool.
"""
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class LineItem:
    description: str
    quantity: Optional[float]
    unit_price: Optional[float]
    total: Optional[float]
    raw_text: str = ""


@dataclass
class Invoice:
    source_file: str
    supplier: Optional[str] = None
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    currency: Optional[str] = None
    line_items: list[LineItem] = field(default_factory=list)
    grand_total: Optional[float] = None
    extraction_method: str = "text"  # "text", "ocr" or "ocr_failed"
    warnings: list[str] = field(default_factory=list)
