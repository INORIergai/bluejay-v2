"""Bounded, inert previews of already authorized, integrity-checked Office artifacts."""

from io import BytesIO
from zipfile import ZipFile
import re

from defusedxml.ElementTree import fromstring

LIMIT = 8 * 1024 * 1024


def office_preview(blob: bytes, suffix: str) -> dict:
    remaining = LIMIT
    with ZipFile(BytesIO(blob)) as archive:
        if len(archive.infolist()) > 2048:
            raise ValueError("Too many parts")

        def xml(path):
            nonlocal remaining
            info = archive.getinfo(path)
            if info.file_size > remaining:
                raise ValueError("Preview too large")
            remaining -= info.file_size
            return fromstring(archive.read(info), forbid_dtd=True)

        def words(element):
            return "".join(node.text or "" for node in element.iterfind(".//{*}t"))[:2000]

        if suffix == ".docx":
            body = xml("word/document.xml").find("{*}body")
            if body is None:
                raise ValueError("Missing document")
            blocks = []
            for part in list(body)[:120]:
                if part.tag.endswith("}p"):
                    style = part.find("{*}pPr/{*}pStyle")
                    blocks.append(
                        dict(
                            text=words(part),
                            style=next(iter(style.attrib.values()), "")
                            if style is not None
                            else "",
                        )
                    )
                elif part.tag.endswith("}tbl"):
                    blocks.append(
                        dict(
                            rows=[
                                [words(c)[:250] for c in row.findall("{*}tc")[:16]]
                                for row in part.findall("{*}tr")[:50]
                            ]
                        )
                    )
            return dict(blocks=blocks)
        if suffix == ".pptx":
            slides = sorted(
                (int(m[1]), p)
                for p in archive.namelist()
                if (m := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", p))
            )
            return dict(
                blocks=[
                    dict(
                        slide=i,
                        text="\n".join(words(p) for p in xml(path).iterfind(".//{*}p"))[:4000],
                    )
                    for i, path in slides[:30]
                ]
            )
        strings = (
            [words(s) for s in xml("xl/sharedStrings.xml")]
            if "xl/sharedStrings.xml" in archive.namelist()
            else []
        )
        sheets = sorted(
            (int(m[1]), p)
            for p in archive.namelist()
            if (m := re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", p))
        )
        blocks = []
        for index, path in sheets[:5]:
            rows = []
            for row in xml(path).iterfind(".//{*}row"):
                cells = []
                for cell in row.findall("{*}c")[:20]:
                    ref = cell.get("r", "")
                    if ref and not re.match("^[A-T][0-9]+$", ref):
                        continue
                    if ref:
                        cells.extend([""] * max(0, ord(ref[0]) - 65 - len(cells)))
                    value = cell.findtext("{*}v") or words(cell)
                    if cell.get("t") == "s":
                        value = strings[int(value)]
                    if not value and cell.find("{*}f") is not None:
                        value = "=" + (cell.findtext("{*}f") or "")
                    cells.append(value[:250])
                rows.append(cells)
                if len(rows) == 80:
                    break
            blocks.append(dict(text=f"工作表 {index}", rows=rows))
        return dict(blocks=blocks)
