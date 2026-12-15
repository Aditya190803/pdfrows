"""pdfrows: rules-based (no AI) PDF table extraction with reusable templates.

    import pdfrows
    table = pdfrows.detect_table("statement.pdf")          # see detected columns
    tpl = pdfrows.Template.from_mapping("My bank", table,
          {"Date": "Date", "Description": "Description", "Amount": ["Debit", "Credit"]},
          required=["Date"])
    pdfrows.TemplateStore().save(tpl)                     # teach the layout once
    pdfrows.extract("next_month.pdf").to_csv("out.csv")   # matching layouts: automatic
"""
from .extractor import (Column, ExtractionError, NoTextError, Table, apply_mapping,
                        detect_table, read_layout)
from .templates import (MATCH_THRESHOLD, NoTemplateMatch, Result, Template, TemplateStore,
                        extract, to_csv)

__version__ = "0.1.0"
__all__ = [
    "Column", "ExtractionError", "NoTextError", "Table", "apply_mapping", "detect_table",
    "read_layout", "MATCH_THRESHOLD", "NoTemplateMatch", "Result", "Template", "TemplateStore",
    "extract", "to_csv", "__version__",
]
