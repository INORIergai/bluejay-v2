"""Bounded text in, in-memory office documents out. No filesystem paths or active content."""

import re
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from defusedxml.ElementTree import fromstring

from app.harness.office import OfficeFile, Section, render

from .workflow import MATERIAL_LIMIT, fragments

UPLOAD_LIMIT = 2 * 1024 * 1024
VERDICTS = {
    "checked": "模型复核未发现问题，使用前请核对原文",
    "attention": "待核对，详见复核意见",
    "incomplete": "部分草稿，未完成复核",
}


def read_material(filename: str, data: bytes) -> str:
    if not 0 < len(data) <= UPLOAD_LIMIT:
        raise ValueError
    suffix = Path(filename).suffix.lower()
    if suffix in (".txt", ".md"):
        text = data.decode("utf-8-sig")
    elif suffix == ".docx":
        with ZipFile(BytesIO(data)) as z:
            if len(z.infolist()) > 2048 or z.namelist().count("word/document.xml") != 1:
                raise ValueError
            info = z.getinfo("word/document.xml")
            if info.file_size > 4 * 1024 * 1024 or info.compress_type not in (0, 8):
                raise ValueError
            body = fromstring(z.read(info), forbid_dtd=True).find("{*}body")
            if body is None:
                raise ValueError
            lines = []
            for part in body:
                if part.tag.endswith("}p"):
                    lines.append("".join(node.text or "" for node in part.iterfind(".//{*}t")))
                elif part.tag.endswith("}tbl"):
                    for row in part.findall("{*}tr"):
                        cells = [
                            "".join(t.text or "" for t in cell.iterfind(".//{*}t"))
                            for cell in row.findall("{*}tc")
                        ]
                        lines.append(" | ".join(cells))
            text = "\n".join(lines)
    else:
        raise ValueError
    text = text.strip()
    if len(text) > MATERIAL_LIMIT or re.search(
        r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffe\uffff]", text
    ):
        raise ValueError
    fragments(text)
    return text


def sections(doc: dict, *, evidence=True) -> list[Section]:
    summary = [VERDICTS[doc["verdict"]]]
    if doc["notice"]:
        summary.append(doc["notice"])
    if doc["summary"]:
        summary.append(doc["summary"])
    result = [Section(heading="摘要" if doc["summary"] else "进度说明", paragraphs=summary)]
    for part in doc["sections"]:
        paragraphs = [part["body"]]
        if evidence:
            for cite in part["citations"]:
                paragraphs.append(f"材料 {cite['source']} · “{cite['quote']}”")
        paragraphs.extend("待核实 · " + gap for gap in part["gaps"])
        result.append(Section(heading=f"{part['index']}. {part['heading']}", paragraphs=paragraphs))
    if doc["issues"]:
        result.append(Section(heading="复核意见", paragraphs=doc["issues"]))
    return result


def markdown(doc: dict, *, evidence=True) -> str:
    def literal(text):
        # Prevent generated links, HTML and images from becoming active when rendered.
        return re.sub(r"([\\\x60*_\[\]<>!#|~])", r"\\\1", text)

    blocks = ["# " + literal(doc["title"])]
    for section in sections(doc, evidence=evidence):
        blocks.append("## " + literal(section.heading))
        blocks.extend(literal(text) for text in section.paragraphs)
    return "\n\n".join(blocks) + "\n"


def word(doc: dict) -> bytes:
    return render(OfficeFile(path="report.docx", title=doc["title"], sections=sections(doc)))
