"""Structured local file text extractors (txt/md/docx/pdf) and heading-aware chunking."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_SENT_RE = re.compile(r"[^。！？!?；;\n]+[。！？!?；;]?")


def _result(status: str, blocks: list[dict[str, Any]] | None = None, error: str = "") -> dict[str, Any]:
    blks = blocks or []
    text = "" if status != "ready" else "\n\n".join(b["text"] for b in blks if b.get("text")).strip()
    if status != "ready":
        blks = []
        text = ""
    return {"status": status, "text": text, "blocks": blks, "error": error}


def _extract_txt_like(path: Path, *, markdown: bool = False) -> dict[str, Any]:
    raw = path.read_bytes()
    text = None
    for enc in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return _result("unsupported", error="文本编码无法识别（非 UTF-8/GB18030）")

    lines = text.splitlines()
    blocks: list[dict[str, Any]] = []
    if not markdown:
        buf: list[str] = []
        start_line = 1

        def flush_buf() -> None:
            nonlocal buf, start_line
            body = "\n".join(s for s in buf).strip()
            if body:
                blocks.append({"text": body, "heading_path": "", "locator": f"行{start_line}"})
            buf = []

        for lineno, line in enumerate(lines, start=1):
            if not line.strip():
                flush_buf()
                continue
            if not buf:
                start_line = lineno
            buf.append(line.strip())
        flush_buf()
        return _result("ready", blocks)

    stack: list[tuple[int, str]] = []
    cur_lines: list[str] = []
    cur_locator = "行1"

    def hp() -> str:
        return " > ".join(t for _lv, t in stack)

    def flush_section() -> None:
        nonlocal cur_lines
        body = "\n".join(cur_lines).strip()
        cur_lines = []
        if body:
            blocks.append({"text": body, "heading_path": hp(), "locator": cur_locator})

    for lineno, line in enumerate(lines, start=1):
        m = _MD_HEADING_RE.match(line.strip())
        if m:
            flush_section()
            level = len(m.group(1))
            title = m.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            cur_locator = title
            cur_lines = [f"{title}"]
        else:
            if line.strip() and not cur_lines:
                cur_locator = cur_locator if stack else f"行{lineno}"
            cur_lines.append(line)
    flush_section()
    if not blocks and text.strip():
        blocks.append({"text": text.strip(), "heading_path": hp(), "locator": "行1"})
    return _result("ready", blocks)


def _cell_text(cell: Any) -> str:
    parts = [p.strip() for p in str(cell.text or "").splitlines() if p.strip()]
    return " ".join(parts)


def _row_cells_text(row: Any) -> list[str]:
    vals: list[str] = []
    prev_tc = None
    for cell in row.cells:
        tc = cell._tc
        txt = _cell_text(cell)
        if prev_tc is not None and tc is prev_tc:
            continue
        vals.append(txt)
        prev_tc = tc
    return vals


def _extract_docx(path: Path) -> dict[str, Any]:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(str(path))
    blocks: list[dict[str, Any]] = []
    stack: list[tuple[int, str]] = []
    para_no = 0
    table_no = 0

    for child in doc.element.body.iterchildren():
        tag = str(child.tag)
        if tag.endswith("}p"):
            para = Paragraph(child, doc)
            txt = (para.text or "").strip()
            if not txt:
                continue
            style_name = ""
            try:
                style_name = str(para.style.name or "") if para.style is not None else ""
            except Exception:
                style_name = ""
            low = style_name.lower()
            if low.startswith("heading") or style_name.startswith("标题"):
                m = re.search(r"(\d+)", style_name)
                level = int(m.group(1)) if m else 1
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, txt))
                hp = " > ".join(t for _lv, t in stack)
                para_no += 1
                blocks.append({
                    "text": txt,
                    "heading_path": hp,
                    "locator": f"段落{para_no}",
                })
            else:
                para_no += 1
                hp = " > ".join(t for _lv, t in stack)
                blocks.append({
                    "text": txt,
                    "heading_path": hp,
                    "locator": f"段落{para_no}",
                })
        elif tag.endswith("}tbl"):
            table = Table(child, doc)
            table_no += 1
            rows_text = [" | ".join(_row_cells_text(r)) for r in table.rows]
            rows_text = [r for r in rows_text if r.strip(" |")]
            if not rows_text:
                continue
            header = rows_text[0]
            body_lines = rows_text[1:] or [""]
            text = "\n".join([f"表头：{header}"] + body_lines).strip()
            hp = " > ".join(t for _lv, t in stack)
            blocks.append({
                "text": text,
                "heading_path": hp,
                "locator": f"表格{table_no}",
                "is_table": True,
            })
    return _result("ready", blocks)


def _extract_pdf(path: Path) -> dict[str, Any]:
    import pdfplumber

    blocks: list[dict[str, Any]] = []
    total_chars = 0
    with pdfplumber.open(str(path)) as pdf:
        page_count = len(pdf.pages)
        for idx, page in enumerate(pdf.pages, start=1):
            txt = page.extract_text() or ""
            stripped = txt.strip()
            non_ws = len(re.sub(r"\s+", "", stripped))
            total_chars += non_ws
            if not stripped:
                continue
            first_line = stripped.splitlines()[0].strip() if stripped.splitlines() else ""
            hp = first_line if 0 < len(first_line) <= 40 and "。" not in first_line else ""
            blocks.append({
                "text": stripped,
                "heading_path": hp,
                "locator": f"page:{idx}",
            })
    if page_count > 0 and total_chars / page_count < 20:
        return _result("scanned")
    return _result("ready", blocks)


def extract_file(path: str | Path) -> dict[str, Any]:
    """Extract text and ordered structured blocks from a local file."""
    try:
        p = Path(path)
        if not p.is_file():
            return _result("error", error=f"文件不存在：{p}")
        ext = p.suffix.lower()
        if ext == ".txt":
            return _extract_txt_like(p, markdown=False)
        if ext == ".md":
            return _extract_txt_like(p, markdown=True)
        if ext == ".docx":
            return _extract_docx(p)
        if ext == ".pdf":
            return _extract_pdf(p)
        raw = p.read_bytes()
        try:
            txt = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            return _result("unsupported", error=f"不支持的文件格式：{ext or '(无扩展名)'}")
        blocks = []
        for idx, line in enumerate(txt.splitlines(), start=1):
            if line.strip():
                blocks.append({"text": line.strip(), "heading_path": "", "locator": f"行{idx}"})
        return _result("ready", blocks)
    except Exception as exc:  # noqa: BLE001 - extractors must never crash callers
        return _result("error", error=f"{type(exc).__name__}: {exc}")


def _split_long_text(text: str, max_chars: int) -> list[str]:
    pieces: list[str] = []
    buf = ""
    for m in _SENT_RE.finditer(text):
        s = m.group(0).strip()
        if not s:
            continue
        if len(s) > max_chars:
            if buf:
                pieces.append(buf)
                buf = ""
            for start in range(0, len(s), max_chars):
                pieces.append(s[start : start + max_chars])
        elif buf and len(buf) + len(s) > max_chars:
            pieces.append(buf)
            buf = s
        else:
            buf += s
    if buf.strip():
        pieces.append(buf.strip())
    return pieces or [text[:max_chars]]


def _split_table_block(block: dict[str, Any], max_chars: int) -> list[dict[str, Any]]:
    text = str(block.get("text") or "").strip()
    lines = [ln for ln in text.splitlines() if ln.strip()]
    hp = str(block.get("heading_path") or "")
    loc = str(block.get("locator") or "")
    if not lines:
        return []
    header = lines[0] if lines[0].startswith("表头：") else f"表头：{lines[0]}"
    rows = lines[1:]
    out: list[dict[str, Any]] = []
    if not rows:
        return [{"text": header, "heading_path": hp, "locator": loc}]
    cur = header
    for r in rows:
        candidate = f"{cur}\n{r}"
        if len(candidate) > max_chars and cur != header:
            out.append({"text": cur, "heading_path": hp, "locator": loc})
            cur = f"{header}\n{r}"
        else:
            cur = candidate
    if cur.strip():
        out.append({"text": cur, "heading_path": hp, "locator": loc})
    return out


def split_structured_blocks(
    blocks: list[dict[str, Any]], max_chars: int = 700
) -> list[dict[str, Any]]:
    """Merge adjacent small blocks sharing heading_path; keep tables whole with repeated header."""
    max_chars = max(100, int(max_chars or 700))
    out: list[dict[str, Any]] = []
    cur_text = ""
    cur_hp = ""
    cur_loc = ""

    def flush() -> None:
        nonlocal cur_text
        if cur_text.strip():
            out.append({"text": cur_text.strip(), "heading_path": cur_hp, "locator": cur_loc})
        cur_text = ""

    for b in blocks or []:
        text = str(b.get("text") or "").strip()
        if not text:
            continue
        hp = str(b.get("heading_path") or "")
        loc = str(b.get("locator") or "")
        if b.get("is_table") or text.startswith("表头："):
            flush()
            out.extend(_split_table_block(b, max_chars))
            continue
        parts = [text] if len(text) <= max_chars else _split_long_text(text, max_chars)
        for part in parts:
            if not cur_text:
                cur_text = part
                cur_hp = hp
                cur_loc = loc
            elif hp == cur_hp and len(cur_text) + 1 + len(part) <= max_chars:
                cur_text = f"{cur_text}\n{part}"
                if not cur_loc and loc:
                    cur_loc = loc
            else:
                flush()
                cur_text = part
                cur_hp = hp
                cur_loc = loc
    flush()
    return out
