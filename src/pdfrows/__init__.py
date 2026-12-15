"""pdfrows: rules-based (no AI) PDF table extraction with reusable templates.

    import pdfrows
    table = pdfrows.detect_table("statement.pdf")          # see detected columns
    tpl = pdfrows.Template.from_mapping("My bank", table,
          {"Date": "Date", "Description": "Description", "Amount": ["Debit", "Credit"]},
          required=["Date"], types={"Date": "date:dmy"})
    pdfrows.TemplateStore().save(tpl)                     # teach the layout once
    pdfrows.extract("next_month.pdf").to_csv("out.csv")   # matching layouts: automatic

Scanned PDFs: pdfrows.detect_table("scan.pdf", ocr=True) (needs the Tesseract program).
"""
from .extractor import (
                        Column,
                        ExtractionError,
                        NoTextError,
                        PasswordError,
                        Table,
                        apply_mapping,
                        detect_table,
                        parse_pages,
                        read_layout,
)
from .normalize import check_type, convert
from .templates import MATCH_THRESHOLD, NoTemplateMatch, Result, Template, TemplateStore, extract, to_csv

__version__ = "0.2.0"
__all__ = [
    "Column", "ExtractionError", "NoTextError", "PasswordError", "Table", "apply_mapping",
    "detect_table", "parse_pages", "read_layout", "check_type", "convert", "MATCH_THRESHOLD",
    "NoTemplateMatch", "Result", "Template", "TemplateStore", "extract", "to_csv", "__version__",
]
