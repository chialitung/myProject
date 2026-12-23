from __future__ import annotations

import pytest

from app.api.ai import get_ai_gateway_dep
from app.modules.ai.gateway import AiGateway, FakeProvider
from app.platform.config import paths_for_db

ALLOWED_MATRIX = {
    "task": ("title", "detail", "progress", "result"),
    "risk": ("title", "desc", "action", "note", "progress"),
    "agenda": ("title", "detail", "conclusion", "progress"),
    "requirement": ("title", "description", "progress"),
}

SIX_KEYS = ("issue", "quote", "replacement", "reason", "effect", "question")


@pytest.fixture
def field_gateway(app):
    default_items = [
        {
            "issue": "措辞",
            "quote": "原句",
            "replacement": "改写后句子。",
            "reason": "措辞啰嗦",
            "effect": "更简洁",
            "question": "",
        },
        {
            "issue": "逻辑",
            "quote": "矛盾句",
            "replacement": "",
            "reason": "前后矛盾",
        },
    ]
    fp = FakeProvider(by_purpose={"field_review": {"items": default_items}})
    gw = AiGateway(
        app.state.ctx.db_path,
        paths_for_db(app.state.ctx.db_path).config_dir,
        provider=fp,
    )
    app.dependency_overrides[get_ai_gateway_dep] = lambda: gw
    yield fp
    app.dependency_overrides.pop(get_ai_gateway_dep, None)


def test_all_allowed_fields_return_200_and_valid_prompt(client, field_gateway):
    prompts = {}
    for kind, fields in ALLOWED_MATRIX.items():
        for field in fields:
            r = client.post(
                "/api/v2/ai/field-review",
                json={"kind": kind, "field": field, "text": f"{kind}.{field} 原文内容"},
            )
            assert r.status_code == 200, r.text
            body = r.json()
            data = body["data"]
            assert isinstance(body["revision"], int)
            assert data["model"] == "fake-model"
            assert data["cached"] is False
            assert len(data["items"]) == (1 if field == "title" else 2)
            for item in data["items"]:
                assert set(item) == set(SIX_KEYS)
                assert all(isinstance(item[k], str) for k in SIX_KEYS)
            if field != "title":
                assert data["items"][1]["effect"] == "" and data["items"][1]["question"] == ""

            req = field_gateway.calls[-1]
            assert req.purpose == "field_review"
            assert req.prompt_version == ("field_review.v2" if field == "title" else "field_review.v1")
            assert req.max_tokens == 8192 and req.allow_external is False
            assert req.user_payload["kind"] == kind and req.user_payload["field"] == field
            prompts[(kind, field)] = req.system_prompt

    assert "不得把计划写成完成" in prompts[("task", "progress")]
    assert "业务规则" in prompts[("requirement", "description")]
    assert "40 字" in prompts[("task", "title")]
    assert "需求标题用一句话概括业务功能点。" in prompts[("requirement", "title")]
    for kind in ALLOWED_MATRIX:
        title_prompt = prompts[(kind, "title")]
        assert "纯文本" in title_prompt
        assert "加粗短语" not in title_prompt
        assert "**撤销权限**" not in title_prompt
        assert "标题也用此格式" not in title_prompt
        assert "按完整语义段落给出替换" not in title_prompt
        body_field = {"task": "detail", "risk": "desc", "agenda": "detail", "requirement": "description"}[kind]
        detail_prompt = prompts[(kind, body_field)]
        assert "加粗短语" in detail_prompt and "保留原文的 Markdown" in detail_prompt
        assert "按完整语义段落给出替换" in detail_prompt


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "foo", "field": "title", "text": "标题"},
        {"kind": "requirement", "field": "detail", "text": "正文"},
        {"kind": "task", "field": "bogus", "text": "正文"},
    ],
)
def test_invalid_kind_or_field_returns_422(client, field_gateway, payload):
    r = client.post("/api/v2/ai/field-review", json=payload)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "validation_error"
    assert field_gateway.calls == []


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "task", "field": "detail", "text": "   "},
        {"kind": "task", "field": "title", "text": ""},
        {"kind": "task", "field": "title", "text": " ", "context": {"detail": "  ", "extra": "有效"}},
        {"kind": "task", "field": "detail", "text": "字" * 8001},
        {"kind": "task", "field": "title", "text": "字" * 201},
        {"kind": "task", "field": "detail", "text": 123},
        {"kind": "task", "field": "detail", "text": "正文", "context": ["非对象"]},
    ],
)
def test_empty_overlong_or_bad_type_returns_422(client, field_gateway, payload):
    r = client.post("/api/v2/ai/field-review", json=payload)
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "validation_error"
    assert field_gateway.calls == []


def _install_script(app, script_items: list) -> FakeProvider:
    fp = FakeProvider(by_purpose={"field_review": script_items})
    gw = AiGateway(
        app.state.ctx.db_path,
        paths_for_db(app.state.ctx.db_path).config_dir,
        provider=fp,
    )
    app.dependency_overrides[get_ai_gateway_dep] = lambda: gw
    return fp


def _title_item(replacement: str, quote: str = "") -> dict:
    return {
        "issue": "措辞",
        "quote": quote,
        "replacement": replacement,
        "reason": "**生成**：概括核心功能",
        "effect": "简明",
        "question": "",
    }


def test_empty_title_with_context_returns_200_and_passes_clean_context(client, app):
    fp = _install_script(app, [{"items": [_title_item("按部门批量导出报表")]}])
    try:
        r = client.post(
            "/api/v2/ai/field-review",
            json={
                "kind": "task",
                "field": "title",
                "text": "",
                "context": {"detail": "支持按部门批量导出报表", "progress": "   ", "owner": "张三"},
            },
        )
        assert r.status_code == 200, r.text
        items = r.json()["data"]["items"]
        assert len(items) == 1 and items[0]["replacement"] == "按部门批量导出报表" and items[0]["quote"] == ""
        assert fp.calls[-1].user_payload["context"] == {"detail": "支持按部门批量导出报表"}
    finally:
        app.dependency_overrides.pop(get_ai_gateway_dep, None)


@pytest.mark.parametrize(
    "kind,context,expected_label",
    [
        ("task", {"result": "已完成导出模块联调"}, "完成结果"),
        ("risk", {"note": "供应商确认周五前给出补丁"}, "解决说明或备注"),
        ("agenda", {"conclusion": "同意按方案 B 上线"}, "处理结论"),
    ],
)
def test_empty_title_accepts_other_filled_parameters(client, app, kind, context, expected_label):
    fp = _install_script(app, [{"items": [_title_item("供应商补丁上线推进")]}])
    try:
        r = client.post(
            "/api/v2/ai/field-review",
            json={"kind": kind, "field": "title", "text": "  ", "context": context},
        )
        assert r.status_code == 200, r.text
        payload = fp.calls[-1].user_payload
        assert payload["text"] == ""
        assert payload["context"] == context
        assert payload["context_labels"][next(iter(context))] == expected_label
    finally:
        app.dependency_overrides.pop(get_ai_gateway_dep, None)


def test_empty_title_retries_once_when_first_output_invalid(client, app):
    invalid = {"items": [_title_item("第一行\n第二行，" + "超长标题文字" * 8)]}
    fp = _install_script(app, [invalid, {"items": [_title_item("供应商批量导出标题")]}])
    try:
        r = client.post(
            "/api/v2/ai/field-review",
            json={"kind": "task", "field": "title", "text": "", "context": {"detail": "批量导出"}},
        )
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        assert len(data["items"]) == 1
        assert data["items"][0]["replacement"] == "供应商批量导出标题"
        assert len(fp.calls) == 2
        assert fp.calls[1].user_payload.get("attempt") == 2
        assert "纯文本、不含 Markdown 标记" in fp.calls[1].user_payload["retry_hint"]
        assert fp.calls[1].user_payload != fp.calls[0].user_payload
    finally:
        app.dependency_overrides.pop(get_ai_gateway_dep, None)


def test_empty_title_returns_clear_422_when_generation_invalid_twice(client, app):
    _install_script(app, [
        {"items": [_title_item("**" + "超" * 41 + "**")]},
        {"items": [_title_item("**")]},
    ])
    try:
        r = client.post(
            "/api/v2/ai/field-review",
            json={"kind": "requirement", "field": "title", "text": "", "context": {"description": "权限需求"}},
        )
        assert r.status_code == 422, r.text
        assert "40 字" in r.json()["error"]["message"]
    finally:
        app.dependency_overrides.pop(get_ai_gateway_dep, None)


def test_items_with_unknown_issue_or_non_dict_are_filtered(client, app):
    items = [
        {"issue": issue, "quote": "q", "replacement": "r", "reason": "why"}
        for issue in ("措辞", "逻辑", "歧义", "缺失")
    ] + [
        {"issue": "未变", "quote": "q", "replacement": "r", "reason": "why"},
        {"issue": "改", "quote": "q", "replacement": "r", "reason": "why"},
        {"issue": "", "quote": "q", "replacement": "r", "reason": "why"},
        "not-a-dict",
    ]
    fp = FakeProvider(by_purpose={"field_review": {"items": items}})
    gw = AiGateway(app.state.ctx.db_path, paths_for_db(app.state.ctx.db_path).config_dir, provider=fp)
    app.dependency_overrides[get_ai_gateway_dep] = lambda: gw
    try:
        r = client.post(
            "/api/v2/ai/field-review",
            json={"kind": "task", "field": "detail", "text": "一段待审查的原文"},
        )
    finally:
        app.dependency_overrides.pop(get_ai_gateway_dep, None)
    assert r.status_code == 200, r.text
    result_items = r.json()["data"]["items"]
    assert [it["issue"] for it in result_items] == ["措辞", "逻辑", "歧义", "缺失"]
    assert all(set(it) == set(SIX_KEYS) for it in result_items)


def test_title_prompt_override_order_and_non_title_unchanged():
    from app.modules.ai.field_review import (
        OPTIMIZE_FIELD_RULES,
        OPTIMIZE_TITLE_RULES,
        REVIEW_BASE_PROMPT,
        REVIEW_SUFFIX,
        _system_prompt,
    )

    for kind in ALLOWED_MATRIX:
        p = _system_prompt(kind, "title")
        assert OPTIMIZE_TITLE_RULES in p
        assert "REVIEW_SUFFIX" not in p
        assert p.startswith(REVIEW_BASE_PROMPT + OPTIMIZE_TITLE_RULES)
        assert p.index("标题优先规则") > p.index("保留原文的 Markdown")
        assert "标题的 replacement 必须去掉 Markdown 标记，输出纯文本" in p
        assert "quote 仍须逐字保留原文" in p

    detail_p = _system_prompt("task", "detail")
    assert detail_p == REVIEW_BASE_PROMPT + (
        "优化后全文不超过4000字。多个独立要点可用 Markdown 分行。"
        + OPTIMIZE_FIELD_RULES[("task", "detail")]
    ) + REVIEW_SUFFIX


def test_non_empty_title_replacement_cleaned_quote_verbatim_and_empty_dropped(client, app):
    fp = _install_script(app, [{
        "items": [
            _title_item("## **导出能力** `API` [说明](https://example.com)", quote="**原标题** `API`"),
            _title_item("~~旧~~", quote="保留"),
            _title_item("**"),
        ]
    }])
    try:
        r = client.post(
            "/api/v2/ai/field-review",
            json={"kind": "task", "field": "title", "text": "**原标题** `API`"},
        )
        assert r.status_code == 200, r.text
        items = r.json()["data"]["items"]
        assert len(items) == 2
        assert items[0]["replacement"] == "导出能力 API 说明"
        assert items[0]["quote"] == "**原标题** `API`"
        assert items[1]["replacement"] == "旧"
        assert items[1]["quote"] == "保留"
        assert len(fp.calls) == 1
    finally:
        app.dependency_overrides.pop(get_ai_gateway_dep, None)


def test_empty_title_marked_within_40_accepted_plain_over_40_rejected(client, app):
    _install_script(app, [
        {"items": [_title_item("**" + "字" * 41 + "**")]},
        {"items": [_title_item("标" * 41)]},
    ])
    try:
        r = client.post(
            "/api/v2/ai/field-review",
            json={"kind": "task", "field": "title", "text": "", "context": {"detail": "功能说明"}},
        )
        assert r.status_code == 422, r.text
    finally:
        app.dependency_overrides.pop(get_ai_gateway_dep, None)

    _install_script(app, [{"items": [_title_item("**" + "字" * 38 + "**")]}])
    try:
        r = client.post(
            "/api/v2/ai/field-review",
            json={"kind": "task", "field": "title", "text": "", "context": {"detail": "另一段功能说明"}},
        )
        assert r.status_code == 200, r.text
        assert r.json()["data"]["items"][0]["replacement"] == "字" * 38
    finally:
        app.dependency_overrides.pop(get_ai_gateway_dep, None)
