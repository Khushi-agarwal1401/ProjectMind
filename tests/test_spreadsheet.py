import csv
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path

from projectmind.spreadsheet import audit_sheet, render_sheet_html


@unittest.skipUnless(find_spec("openpyxl"), "spreadsheet adapter needs optional openpyxl dependency")
class SpreadsheetAuditTests(unittest.TestCase):
    def test_reports_formula_anomalies_hidden_dimensions_and_source_tie_out(self):
        import openpyxl
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            workbook = openpyxl.Workbook()
            sheet = workbook.active
            sheet.title = "Summary"
            sheet.append(["Revenue", "Calculated"])
            sheet.append([10, "=A2*1.1"])
            sheet.append([20, "=A3*1.1"])
            sheet.append([30, "=A4*1.2"])
            sheet.append(["Revenue Total", 60, "=SUM(A1:A3)"])
            sheet.row_dimensions[3].hidden = True
            sheet["C1"] = "#REF!"
            file = root / "book.xlsx"
            workbook.save(file)
            source = root / "source.csv"
            with source.open("w", newline="", encoding="utf-8") as handle:
                csv.writer(handle).writerows([["Revenue Total", 70]])
            report = audit_sheet(file, source)
            kinds = {item["kind"] for item in report["findings"]}
            self.assertEqual(report["grade"], "Broken")
            self.assertTrue({"formula_error", "inconsistent_formula", "hardcoded_number", "hidden_row", "short_range"} <= kinds)
            self.assertIn("source_tie_out", kinds)
            page = render_sheet_html(report)
            self.assertIn("Spreadsheet audit", page)
            self.assertNotIn("<script", page.lower())


class SpreadsheetOptionalTests(unittest.TestCase):
    def test_missing_optional_dependency_is_an_honest_skip(self):
        if find_spec("openpyxl"):
            self.skipTest("openpyxl is installed; the full adapter path is tested instead")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "book.xlsx"
            path.write_bytes(b"placeholder")
            result = audit_sheet(path)
            self.assertEqual(result["status"], "skipped")
            self.assertEqual(result["grade"], "Unverified")


if __name__ == "__main__":
    unittest.main()
