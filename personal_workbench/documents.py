"""Bounded, local document extraction and Word export for the workbench."""

from __future__ import annotations

import csv
import io
from pathlib import PurePath
import re
from zipfile import BadZipFile, ZipFile


MAX_FILE_BYTES = 20 * 1024 * 1024
MAX_OFFICE_BYTES = 128 * 1024 * 1024
MAX_OFFICE_MEMBER_BYTES = 32 * 1024 * 1024
MAX_OFFICE_MEMBERS = 4096
MAX_PDF_PAGES = 250
MAX_WORKSHEETS = 40
MAX_WORKSHEET_ROWS = 20_000
MAX_WORKSHEET_COLUMNS = 128
MAX_TEXT_CHARS = 500_000
MAX_CHUNKS = 5000
CHUNK_CHARS = 1100


class DocumentError(ValueError):
    """An actionable, user-visible document error."""


class _ExtractedText:
    def __init__(self) -> None:
        self.chunks: list[dict[str, str]] = []
        self.length = 0

    def add(self, locator: str, text: str) -> None:
        text = text.strip()
        if not text:
            return
        self.length += len(text)
        if self.length > MAX_TEXT_CHARS:
            raise DocumentError("文档可提取的文字过多，请拆分后分别上传。")
        offset = 0
        part = 1
        while offset < len(text):
            end = min(offset + CHUNK_CHARS, len(text))
            if end < len(text):
                line_break = text.rfind("\n", offset + CHUNK_CHARS // 2, end)
                if line_break != -1:
                    end = line_break + 1
            section = text[offset:end].strip()
            if section:
                suffix = f" · 片段 {part}" if len(text) > CHUNK_CHARS else ""
                self.chunks.append({"locator": locator + suffix, "text": section})
                if len(self.chunks) > MAX_CHUNKS:
                    raise DocumentError("文档的段落或数据行过多，请拆分后分别上传。")
                part += 1
            offset = end


def _validate_office_zip(data: bytes) -> None:
    try:
        with ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_OFFICE_MEMBERS:
                raise DocumentError("Office 文档的内部文件过多，请简化文档后上传。")
            if sum(entry.file_size for entry in entries) > MAX_OFFICE_BYTES:
                raise DocumentError("Office 文档解压后的体积过大，请拆分后上传。")
            if any(entry.file_size > MAX_OFFICE_MEMBER_BYTES for entry in entries):
                raise DocumentError("Office 文档包含过大的内部文件，请拆分后上传。")
            if any(entry.flag_bits & 1 for entry in entries):
                raise DocumentError("Office 文档已加密，请另存为无密码的副本后上传。")
    except BadZipFile as exc:
        if data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
            raise DocumentError("无法读取加密或旧版 Office 文档，请另存为无密码的 DOCX 或 XLSX。") from exc
        raise DocumentError("Office 文档格式无效或文件已损坏，请检查后重新上传。") from exc


def _decode_text(data: bytes) -> str:
    if b"\x00" in data:
        raise DocumentError("无法将文件识别为文本，请另存为 UTF-8 或 GB18030 编码。")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DocumentError("无法读取文件编码，请另存为 UTF-8 或 GB18030 后上传。")


def _line_locator(start: int, end: int) -> str:
    return f"第 {start} 行" if start == end else f"第 {start}–{end} 行"


def _text(data: bytes, out: _ExtractedText) -> None:
    lines = _decode_text(data).splitlines()
    start = 1
    block: list[str] = []
    block_size = 0
    for number, line in enumerate(lines, 1):
        if block and (not line.strip() or block_size + len(line) + 1 > CHUNK_CHARS):
            out.add(_line_locator(start, number - 1), "\n".join(block))
            block = []
            block_size = 0
        if line.strip():
            if not block:
                start = number
            block.append(line)
            block_size += len(line) + 1
    if block:
        out.add(_line_locator(start, len(lines)), "\n".join(block))


def _csv(data: bytes, out: _ExtractedText) -> None:
    value = _decode_text(data)
    try:
        delimiters = csv.Sniffer().sniff(value[:8192], delimiters=",;\t")
    except csv.Error:
        delimiters = csv.excel
    reader = csv.reader(io.StringIO(value, newline=""), delimiters, strict=True)
    end = 0
    for row in reader:
        start, end = end + 1, reader.line_num
        if not any(cell.strip() for cell in row):
            continue
        out.add(_line_locator(start, end), " | ".join(cell.strip() for cell in row))


def _docx(data: bytes, out: _ExtractedText) -> None:
    from docx import Document
    from docx.table import Table

    document = Document(io.BytesIO(data))
    paragraph_number = 0
    table_number = 0
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            table_number += 1
            for row_number, row in enumerate(item.rows, 1):
                cells: list[str] = []
                previous = None
                for cell in row.cells:
                    if cell._tc is not previous:
                        cells.append(cell.text.strip())
                        previous = cell._tc
                if any(cells):
                    out.add(f"表 {table_number} · 第 {row_number} 行", " | ".join(cells))
            continue
        paragraph_number += 1
        out.add(f"第 {paragraph_number} 段", item.text)


def _pdf(data: bytes, out: _ExtractedText) -> None:
    from pypdf import PdfReader

    if b"%PDF-" not in data[:1024]:
        raise DocumentError("PDF 格式无效或文件已损坏，请检查后重新上传。")
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise DocumentError("PDF 已加密，请另存为无密码的副本后上传。")
    if len(reader.pages) > MAX_PDF_PAGES:
        raise DocumentError(f"PDF 超过 {MAX_PDF_PAGES} 页，请拆分后上传。")
    for page_number, page in enumerate(reader.pages, 1):
        out.add(f"第 {page_number} 页", page.extract_text() or "")
    if not out.chunks:
        raise DocumentError("PDF 中没有可提取的文字。如果是扫描件，请先做 OCR 或上传可复制文字的版本。")


def _xlsx(data: bytes, out: _ExtractedText) -> None:
    from openpyxl import load_workbook
    from openpyxl.utils.cell import get_column_letter

    workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    try:
        if len(workbook.worksheets) > MAX_WORKSHEETS:
            raise DocumentError(f"Excel 工作簿超过 {MAX_WORKSHEETS} 张工作表，请拆分后上传。")
        for sheet in workbook.worksheets:
            if sheet.max_column and sheet.max_column > MAX_WORKSHEET_COLUMNS:
                raise DocumentError(f"工作表「{sheet.title}」超过 {MAX_WORKSHEET_COLUMNS} 列，请拆分后上传。")
            if sheet.max_row and sheet.max_row > MAX_WORKSHEET_ROWS:
                raise DocumentError(f"工作表「{sheet.title}」超过 {MAX_WORKSHEET_ROWS} 行，请拆分后上传。")
            sheet.reset_dimensions()
            for row_number, row in enumerate(sheet.iter_rows(values_only=True), 1):
                if row_number > MAX_WORKSHEET_ROWS or len(row) > MAX_WORKSHEET_COLUMNS:
                    raise DocumentError(f"工作表「{sheet.title}」的行列过多，请拆分后上传。")
                filled = [i for i, cell in enumerate(row) if cell is not None and str(cell).strip()]
                if not filled:
                    continue
                start, end = filled[0], filled[-1]
                first = f"{get_column_letter(start + 1)}{row_number}"
                last = f"{get_column_letter(end + 1)}{row_number}"
                cell_range = first if start == end else f"{first}:{last}"
                values = ("" if cell is None else str(cell) for cell in row[start:end + 1])
                out.add(f"{sheet.title}!{cell_range}", " | ".join(values))
    finally:
        workbook.close()


_PARSERS = {
    ".docx": _docx,
    ".pdf": _pdf,
    ".xlsx": _xlsx,
    ".csv": _csv,
    ".md": _text,
    ".txt": _text,
}


def extract_document(filename: str, data: bytes) -> list[dict[str, str]]:
    """Extract text in document order with human-readable source locators."""
    suffix = PurePath(filename).suffix.casefold()
    if suffix not in _PARSERS:
        raise DocumentError("暂不支持此文档格式。请上传 DOCX、PDF、XLSX、CSV、MD 或 TXT。")
    if not data:
        raise DocumentError("文件为空，请选择有内容的文件。")
    if len(data) > MAX_FILE_BYTES:
        raise DocumentError("单个文件超过 20 MB，请拆分后分别上传。")

    if suffix in {".docx", ".xlsx"}:
        _validate_office_zip(data)
    out = _ExtractedText()
    try:
        _PARSERS[suffix](data, out)
    except DocumentError:
        raise
    except ImportError as exc:
        raise DocumentError("运行环境缺少文档解析组件，请安装工作台依赖后重试。") from exc
    except Exception as exc:
        raise DocumentError("无法读取该文档，请检查格式、损坏或密码保护后重新上传。") from exc
    if not out.chunks:
        raise DocumentError("文档中没有可提取的文字或数据。")
    return out.chunks


_MARKDOWN_HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)\s*$")
_MARKDOWN_LIST = re.compile(r"^\s*(?:([-*+])|([0-9]+)[.)])\s+(.+)$")
_MARKDOWN_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
_MARKDOWN_RULE = re.compile(r"^\s*(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})$")
_INLINE_MARKUP = re.compile(
    r"(\*\*[^*\n]+\*\*|__[^_\n]+__|`[^`\n]+`|\*[^*\n]+\*|(?<!\w)_[^_\n]+_(?!\w))"
)
_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _inline_runs(paragraph, value: str) -> None:
    for position, part in enumerate(_INLINE_MARKUP.split(value)):
        if not part:
            continue
        if position % 2 == 0:
            paragraph.add_run(part)
        elif part.startswith(("**", "__")):
            paragraph.add_run(part[2:-2]).bold = True
        elif part.startswith("`"):
            paragraph.add_run(part[1:-1]).font.name = "Consolas"
        else:
            paragraph.add_run(part[1:-1]).italic = True


def _table_cells(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|") and not line.endswith(r"\|"):
        line = line[:-1]
    return [cell.strip().replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", line)]


def _is_table_header(line: str, following: str) -> bool:
    if "|" not in line or "|" not in following:
        return False
    cells = _table_cells(following)
    return len(cells) == len(_table_cells(line)) and all(
        re.fullmatch(r":?-{3,}:?", cell) for cell in cells
    )


def export_docx(title: str, markdown: str) -> bytes:
    """Make an editable Word document from the workbench's Markdown draft."""
    from docx import Document
    from docx.oxml.ns import qn

    document = Document()
    for name in ("Normal", "Title", "Heading 1", "Heading 2", "Heading 3", "List Bullet", "List Number", "Quote"):
        style = document.styles[name]
        style.font.name = "Microsoft YaHei"
        style.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")

    title = _INVALID_XML.sub("", title).strip() or "工作初稿"
    document.core_properties.title = title
    document.add_heading(title, level=0)
    lines = _INVALID_XML.sub("", markdown).splitlines()
    position = 0
    fence = ""
    first_content = True
    while position < len(lines):
        line = lines[position]
        position += 1
        marker = _MARKDOWN_FENCE.match(line)
        if fence:
            if marker and marker.group(1)[0] == fence[0] and len(marker.group(1)) >= len(fence):
                fence = ""
            else:
                document.add_paragraph(style="No Spacing").add_run(line).font.name = "Consolas"
            continue
        if not line.strip():
            continue
        if marker:
            fence = marker.group(1)
        elif heading := _MARKDOWN_HEADING.match(line):
            heading_text = re.sub(r"\s+#+$", "", heading.group(2))
            if not (first_content and heading.group(1) == "#" and heading_text == title):
                _inline_runs(document.add_heading(level=min(len(heading.group(1)), 3)), heading_text)
        elif position < len(lines) and _is_table_header(line, lines[position]):
            cells = _table_cells(line)
            table = document.add_table(rows=1, cols=len(cells))
            table.style = "Table Grid"
            for cell, value in zip(table.rows[0].cells, cells):
                _inline_runs(cell.paragraphs[0], value)
                for run in cell.paragraphs[0].runs:
                    run.bold = True
            position += 1
            while position < len(lines) and "|" in lines[position]:
                values = _table_cells(lines[position])
                if len(values) != len(cells):
                    break
                row = table.add_row()
                for cell, value in zip(row.cells, values):
                    _inline_runs(cell.paragraphs[0], value)
                position += 1
        elif _MARKDOWN_RULE.match(line):
            document.add_paragraph()
        elif list_item := _MARKDOWN_LIST.match(line):
            style = "List Bullet" if list_item.group(1) else "List Number"
            _inline_runs(document.add_paragraph(style=style), list_item.group(3))
        elif line.lstrip().startswith("> "):
            _inline_runs(document.add_paragraph(style="Quote"), line.lstrip()[2:])
        else:
            _inline_runs(document.add_paragraph(), line)
        first_content = False

    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
