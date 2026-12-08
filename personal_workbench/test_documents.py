import io
import unittest
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from . import documents
from .documents import CHUNK_CHARS, DocumentError, export_docx, extract_document


def serialize(value) -> bytes:
    stream = io.BytesIO()
    value.save(stream)
    return stream.getvalue()


class DocumentTest(unittest.TestCase):
    def test_csv_multiline_gb18030_and_markdown_long_source_spans(self):
        parts = extract_document(
            "工单.CSV",
            '人名,备注\n梁工,"先检查\n后入库"\n'.encode("gb18030"),
        )
        self.assertEqual(parts, [
            {"locator": "第 1 行", "text": "人名 | 备注"},
            {"locator": "第 2–3 行", "text": "梁工 | 先检查\n后入库"},
        ])
        markdown = "# 工作总结\n\n" + "进度" * 650
        chunks = extract_document("总结.md", markdown.encode("utf-8-sig"))
        self.assertEqual(chunks[0]["text"], "# 工作总结")
        self.assertTrue(all(len(chunk["text"]) <= CHUNK_CHARS for chunk in chunks))
        self.assertEqual("".join(chunk["text"] for chunk in chunks[1:]), "进度" * 650)

    def test_docx_extracts_in_document_order_and_exports_editable_sections(self):
        from docx import Document

        document = Document()
        document.add_paragraph("先检查来料")
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "批次"
        table.cell(0, 1).text = "A-7"
        document.add_paragraph("复核后通知")
        self.assertEqual(extract_document("流程.docx", serialize(document)), [
            {"locator": "第 1 段", "text": "先检查来料"},
            {"locator": "表 1 · 第 1 行", "text": "批次 | A-7"},
            {"locator": "第 2 段", "text": "复核后通知"},
        ])

        draft = "# 工作总结\n\n## 待办\n- **对账**\n\n| 项目 | 负责人 |\n| --- | --- |\n| 对账 | 王工 |\n"
        exported = Document(io.BytesIO(export_docx("工作总结", draft)))
        self.assertEqual([paragraph.text for paragraph in exported.paragraphs], ["工作总结", "待办", "对账"])
        self.assertEqual(exported.paragraphs[-1].style.name, "List Bullet")
        self.assertTrue(exported.paragraphs[-1].runs[0].bold)
        self.assertEqual(exported.tables[0].cell(1, 1).text, "王工")

    def test_xlsx_preserves_sheet_and_cell_range(self):
        from openpyxl import Workbook

        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "出货"
        sheet["B3"] = "深圳"
        sheet["D3"] = 0
        workbook.create_sheet("质检")["C2"] = False
        self.assertEqual(extract_document("记录.xlsx", serialize(workbook)), [
            {"locator": "出货!B3:D3", "text": "深圳 |  | 0"},
            {"locator": "质检!C2", "text": "False"},
        ])

    def test_pdf_page_anchors_no_text_and_encrypted(self):
        from pypdf import PdfWriter
        from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

        writer = PdfWriter()
        writer.add_blank_page(width=200, height=200)
        data = io.BytesIO()
        writer.write(data)
        with self.assertRaisesRegex(DocumentError, "OCR"):
            extract_document("扫描.pdf", data.getvalue())

        page = writer.add_blank_page(width=200, height=200)
        fonts = {
            NameObject("/F1"): DictionaryObject({
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            })
        }
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject(fonts)})
        stream = DecodedStreamObject()
        stream.set_data(b"BT /F1 12 Tf 20 30 Td (Quality facts) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(stream)
        data = io.BytesIO()
        writer.write(data)
        self.assertEqual(extract_document("工作.pdf", data.getvalue()), [
            {"locator": "第 2 页", "text": "Quality facts"},
        ])

        writer.encrypt("test-password")
        data = io.BytesIO()
        writer.write(data)
        with self.assertRaisesRegex(DocumentError, "已加密"):
            extract_document("加密.pdf", data.getvalue())

    def test_corrupt_and_oversized_archives_are_reported(self):
        with self.assertRaisesRegex(DocumentError, "损坏"):
            extract_document("损坏.docx", b"broken")
        with self.assertRaisesRegex(DocumentError, "旧版 Office"):
            extract_document("密码.xlsx", bytes.fromhex("D0CF11E0A1B11AE1"))
        with patch.object(documents, "MAX_OFFICE_BYTES", 512):
            payload = io.BytesIO()
            with ZipFile(payload, "w", ZIP_DEFLATED) as archive:
                archive.writestr("xl/worksheets/sheet1.xml", "x" * 1024)
            with self.assertRaisesRegex(DocumentError, "解压后"):
                extract_document("超限.xlsx", payload.getvalue())
        with self.assertRaisesRegex(DocumentError, "格式"):
            extract_document("附件.exe", b"example")


if __name__ == "__main__":
    unittest.main()
