"""Bounded, data-only office rendering. No template code, macros or external fetches."""

from io import BytesIO
from typing import Annotated
from pathlib import Path
import textwrap
from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator

Text = Annotated[str, Field(max_length=4000, pattern=r"^[^\x00-\x08\x0b\x0c\x0e-\x1f]*$")]


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid")
    heading: Text
    paragraphs: list[Text] = Field(default_factory=list, max_length=32)


class OfficeFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=256, pattern=r"\.(docx|xlsx|pptx|pdf)$")
    title: Text = Field(min_length=1, max_length=120)
    sections: list[Section] = Field(default_factory=list, max_length=40)
    columns: list[Text] = Field(default_factory=list, max_length=24)
    rows: list[list[Text | int | FiniteFloat]] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def validate_content(self):
        if len(self.model_dump_json()) > 160000:
            raise ValueError("文档过长，请分卷")
        ext = Path(self.path).suffix
        if any(len(row) != len(self.columns) or not row for row in self.rows):
            raise ValueError("数据行必须与表头列数一致")
        if ext == ".xlsx" and (not self.columns or self.sections):
            raise ValueError("工作簿仅接受 columns 和 rows")
        if ext in (".pptx", ".pdf") and self.columns:
            raise ValueError("演示与简报请使用 sections")
        if ext == ".pptx" and (
            len(self.title) > 40
            or any(
                len(s.heading) > 32
                or len(s.paragraphs) > 5
                or any(len(t) > 45 or "\n" in t for t in s.paragraphs)
                for s in self.sections
            )
        ):
            raise ValueError("请拆分长幻灯片，每页最多五条，每条不超过 45 字")
        return self


def render(data: OfficeFile) -> bytes:
    out = BytesIO()
    ext = Path(data.path).suffix
    if ext == ".docx":
        from docx import Document
        from docx.shared import Pt, RGBColor

        doc = Document()
        doc.styles["Normal"].font.size = Pt(11)
        doc.styles["Heading 1"].font.color.rgb = RGBColor(28, 84, 164)
        doc.add_heading(data.title, 0)
        for section in data.sections:
            doc.add_heading(section.heading, 1)
            for text in section.paragraphs:
                doc.add_paragraph(text)
        if data.columns:
            table = doc.add_table(rows=0, cols=len(data.columns))
            table.style = "Light Shading Accent 1"
            for row in [data.columns, *data.rows]:
                for cell, value in zip(table.add_row().cells, row):
                    cell.text = str(value)
        doc.save(out)
    elif ext == ".xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter

        book = Workbook()
        book.properties.title = data.title
        sheet = book.active
        sheet.title = "数据"
        sheet.freeze_panes = "A2"
        for i, row in enumerate([data.columns, *data.rows], 1):
            for j, value in enumerate(row, 1):
                cell = sheet.cell(i, j, value)
                if isinstance(value, str):
                    cell.data_type = "s"
                if i == 1:
                    cell.font = Font(bold=True, color="FFFFFF")
                    cell.fill = PatternFill("solid", fgColor="2457AB")
                col = sheet.column_dimensions[get_column_letter(j)]
                col.width = min(48, max(col.width, 2 * len(str(value)) + 3))
        sheet.auto_filter.ref = sheet.dimensions
        book.save(out)
    elif ext == ".pptx":
        from pptx import Presentation
        from pptx.util import Inches, Pt
        from pptx.dml.color import RGBColor

        deck = Presentation()
        deck.slide_width = Inches(13.333)
        for i, section in enumerate([Section(heading=data.title), *data.sections]):
            slide = deck.slides.add_slide(deck.slide_layouts[6])
            for n, line in enumerate([section.heading, *section.paragraphs]):
                top = 2.6 if not i else 0.55 + n * 1.05
                frame = slide.shapes.add_textbox(
                    Inches(0.8), Inches(top), Inches(11.7), Inches(1.5 if not i else 1)
                ).text_frame
                frame.word_wrap = True
                p = frame.paragraphs[0]
                p.text = line
                p.font.size = Pt(18 if n else 30 if i else 38)
                p.font.bold = not n
                p.font.color.rgb = RGBColor(41, 56, 80) if n else RGBColor(30, 83, 170)
        deck.save(out)
    else:
        _pdf(data, out)
    return out.getvalue()


def _pdf(data, out):
    """A4 brief with a standard Adobe-GB1 CJK font reference and hex-encoded text."""
    from pypdf import PdfWriter
    from pypdf.generic import (
        DictionaryObject,
        NameObject,
        ArrayObject,
        DecodedStreamObject,
        NumberObject,
        TextStringObject,
    )

    def dictionary(**items):
        return DictionaryObject(
            {
                NameObject("/" + k): NameObject("/" + v) if isinstance(v, str) else v
                for k, v in items.items()
            }
        )

    writer = PdfWriter()
    info = dictionary(
        Registry=TextStringObject("Adobe"),
        Ordering=TextStringObject("GB1"),
        Supplement=NumberObject(4),
    )
    cid = dictionary(
        Type="Font", Subtype="CIDFontType0", BaseFont="STSong-Light", CIDSystemInfo=info
    )
    font = dictionary(
        Type="Font",
        Subtype="Type0",
        BaseFont="STSong-Light",
        Encoding="UniGB-UCS2-H",
        DescendantFonts=ArrayObject([cid]),
    )
    blocks = [(data.title, 20)]
    for section in data.sections:
        blocks.append((section.heading, 15))
        blocks.extend((line, 11) for line in section.paragraphs)
    y = 0
    for text, size in blocks:
        for para in text.splitlines():
            for line in textwrap.wrap(para, width=480 // size):
                if y < 65:
                    page = writer.add_blank_page(width=595, height=842)
                    page[NameObject("/Resources")] = dictionary(Font=dictionary(F1=font))
                    stream = DecodedStreamObject()
                    page[NameObject("/Contents")] = writer._add_object(stream)
                    content = []
                    y = 780
                color = "0.1 0.3 0.64" if size > 11 else "0.12 0.18 0.24"
                content.append(
                    f"BT {color} rg /F1 {size} Tf 52 {y} Td <{line.encode('utf-16-be').hex()}> Tj ET"
                )
                y -= size + 9
                stream.set_data("\n".join(content).encode())
        y -= 5
    writer.write(out)
