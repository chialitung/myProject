from __future__ import annotations

import pytest

from app.domain_common import clean_title, label_for


@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, ""),
        (123, ""),
        ("", ""),
        ("**摘要**：xxx", "摘要：xxx"),
        ("# 一级标题\r\n- 第二行\r> 第三行\n1. 第四行\n123) 第五行", "一级标题 第二行 第三行 第四行 第五行"),
        ("> - ## 嵌套前缀", "嵌套前缀"),
        ("![图片alt](https://x.com/a.png) [链接](https://example.com)", "图片alt 链接"),
        ("**加粗 __粗体__** `代码` ~~删除~~", "加粗 粗体 代码 删除"),
        ("**外层 **内层** 结束**", "外层 内层 结束"),
        ("*斜体* 与 (*注*)", "斜体 与 (注)"),
        ("5*3 和 *.py 和 foo_bar_baz", "5*3 和 *.py 和 foo_bar_baz"),
        ("  多个\t  空白\n\n  行 ", "多个 空白 行"),
        ("**标题**\n- 第二行", "标题 第二行"),
        ("**", ""),
        ("##", ""),
        (":", ":"),
        ("# ** ##", ""),
        ("- 1. > **", ""),
    ],
)
def test_clean_title_cases(raw, expected):
    assert clean_title(raw) == expected


def test_label_for_record_title_uses_clean_title():
    assert label_for("risk", {"title": "## **风险**", "desc": "备用"}) == "风险"
