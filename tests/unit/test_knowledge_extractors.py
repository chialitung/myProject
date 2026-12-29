from __future__ import annotations

from pathlib import Path

import pytest
from docx import Document

from app.modules.knowledge.extractors import extract_file, split_structured_blocks


def _pdf_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf_bytes(page_texts: list[str]) -> bytes:
    n = len(page_texts)
    font_id = 3 + 2 * n
    objs: list[bytes] = [b""] * (font_id + 1)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[2] = f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode()
    for i, txt in enumerate(page_texts):
        pid = 3 + 2 * i
        cid = pid + 1
        lines = [ln for ln in txt.splitlines() if ln.strip()]
        if lines:
            ops = " ".join(f"({_pdf_escape(ln)}) Tj T*" for ln in lines)
            stream = f"BT /F1 12 Tf 72 720 Td 16 TL {ops} ET".encode("latin-1")
        else:
            stream = b""
        objs[pid] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Contents {cid} 0 R /Resources << /Font << /F1 {font_id} 0 R >> >> >>"
        ).encode()
        objs[cid] = b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"
    objs[font_id] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i in range(1, font_id + 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + objs[i] + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {font_id + 1}\n0000000000 65535 f \n".encode()
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {font_id + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


def test_docx_order_and_table_header_repeated_across_split(tmp_path: Path):
    doc = Document()
    doc.add_heading("第一章 总则", level=1)
    doc.add_paragraph("本规则适用于项目验收流程。")
    table = doc.add_table(rows=16, cols=2)
    table.cell(0, 0).text = "角色"
    table.cell(0, 1).text = "职责"
    for i in range(1, 16):
        table.cell(i, 0).text = f"角色{i}"
        table.cell(i, 1).text = f"负责第{i}阶段验收材料的核对与归档，并输出书面确认记录"
    doc.add_paragraph("表格后的补充条款：验收结论由负责人签字确认。")
    path = tmp_path / "rule.docx"
    doc.save(str(path))

    res = extract_file(path)
    assert res["status"] == "ready", res["error"]
    blocks = res["blocks"]
    assert "第一章 总则" in blocks[0]["text"]
    assert blocks[0]["heading_path"] == "第一章 总则"
    assert "本规则适用于项目验收流程。" in blocks[1]["text"]
    table_idx = next(i for i, b in enumerate(blocks) if b.get("is_table"))
    tail_idx = next(i for i, b in enumerate(blocks) if "表格后的补充条款" in b["text"])
    assert table_idx < tail_idx
    assert blocks[table_idx]["locator"] == "表格1"
    assert blocks[table_idx]["heading_path"] == "第一章 总则"

    chunks = split_structured_blocks(blocks, max_chars=200)
    table_chunks = [c for c in chunks if c["text"].startswith("表头：")]
    assert len(table_chunks) >= 2
    assert all(c["text"].startswith("表头：角色 | 职责") for c in table_chunks)
    assert all(c["heading_path"] == "第一章 总则" for c in table_chunks)


def test_split_merges_adjacent_same_heading_and_keeps_table_whole():
    blocks = [
        {"text": "短句一。", "heading_path": "A", "locator": "段落1"},
        {"text": "短句二。", "heading_path": "A", "locator": "段落2"},
        {"text": "其他节。", "heading_path": "B", "locator": "段落3"},
        {"text": "表头：列1 | 列2\n值1 | 值2", "heading_path": "B", "locator": "表格1", "is_table": True},
    ]
    out = split_structured_blocks(blocks, max_chars=500)
    assert len(out) == 3
    assert out[0]["text"] == "短句一。\n短句二。"
    assert out[1]["heading_path"] == "B"
    assert out[2]["text"].startswith("表头：列1 | 列2")


def test_md_heading_paths(tmp_path: Path):
    p = tmp_path / "spec.md"
    p.write_text(
        "# 第一章 总则\n总则正文内容。\n## 1.1 排期\n排期冻结在周二。\n### 细节\n细节说明。\n# 第二章 附则\n附则内容。\n",
        encoding="utf-8",
    )
    res = extract_file(p)
    assert res["status"] == "ready"
    hps = {b["heading_path"] for b in res["blocks"]}
    assert "第一章 总则" in hps
    assert "第一章 总则 > 1.1 排期" in hps
    assert "第一章 总则 > 1.1 排期 > 细节" in hps
    assert "第二章 附则" in hps
    assert all(b["locator"] for b in res["blocks"])


def test_txt_encodings_fallback_and_unsupported_and_error(tmp_path: Path):
    gb = tmp_path / "gb.txt"
    gb.write_bytes("中文排期规则说明：每周三冻结。".encode("gb18030"))
    r_gb = extract_file(gb)
    assert r_gb["status"] == "ready" and "周三冻结" in r_gb["text"]

    u8 = tmp_path / "u8.txt"
    u8.write_bytes("﻿UTF8 BOM 文本内容".encode("utf-8"))
    r_u8 = extract_file(u8)
    assert r_u8["status"] == "ready" and "UTF8 BOM" in r_u8["text"]

    other = tmp_path / "notes.log"
    other.write_text("第一行日志规则\n第二行约束", encoding="utf-8")
    assert extract_file(other)["status"] == "ready"

    bad = tmp_path / "bin.dat"
    bad.write_bytes(bytes(range(256)) * 4)
    assert extract_file(bad)["status"] == "unsupported"

    missing = extract_file(tmp_path / "missing.docx")
    assert missing["status"] == "error" and missing["error"]


def test_pdf_pages_and_scanned(tmp_path: Path):
    p = tmp_path / "two.pdf"
    p.write_bytes(make_pdf_bytes(["Chapter One\nFirst page body text here 123", "Chapter Two\nSecond page rule 456"]))
    r = extract_file(p)
    assert r["status"] == "ready"
    locs = {b["locator"] for b in r["blocks"]}
    assert locs == {"page:1", "page:2"}
    assert "First page body text here 123" in r["text"]

    blank = tmp_path / "blank.pdf"
    blank.write_bytes(make_pdf_bytes(["", "   "]))
    rb = extract_file(blank)
    assert rb["status"] == "scanned"
    assert rb["text"] == "" and rb["blocks"] == [] and rb["error"] == ""


def test_real_onnx_vector_smoke_if_available(monkeypatch):
    vec_py = Path("/home/chialitung/.local/share/tm-board/launcher/vector-py3.12/bin/python")
    model_dir = Path("/home/chialitung/.local/state/tm-board/models/small-qdrant/46fbe35fd4374a00fee7de77dfddaeb6dd6a2c59")
    if not vec_py.is_file() or not model_dir.is_dir():
        pytest.skip("本机向量解释器或模型目录不存在")

    monkeypatch.setenv("TM_BOARD2_VECTOR_PYTHON", str(vec_py))
    monkeypatch.setenv("TM_BOARD2_VECTOR_MODEL_DIR", str(model_dir))
    monkeypatch.setenv("TM_BOARD2_VECTOR_MODEL", "BAAI/bge-small-zh-v1.5")
    from app.modules.knowledge.infrastructure.vector_client import VectorClient

    client = VectorClient(python_path=str(vec_py), hello_timeout=60.0, request_timeout=60.0)
    try:
        vecs = client.embed(["验收规则的冻结时间是什么", "排期冻结时间为每周二。"], timeout=60.0)
        assert len(vecs) == 2
        assert all(len(v) == 512 for v in vecs)
        assert client.status()["dim"] == 512
    finally:
        client.close()
