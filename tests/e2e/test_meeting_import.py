"""Isolated board, real material queue and reviewer, scripted provider."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from playwright.sync_api import expect
from test_m7_ai_and_pages import MAT_LINE_1, MAT_LINE_2, MAT_QUOTE_1, m7_server  # noqa: F401


@pytest.fixture
def meeting_import(browser, m7_server):  # noqa: F811
    root = Path(m7_server["state_dir"]) / "meetings" / "board.sqlite3"
    root.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    turns = [
        dict(start=i * 16000, end=(i + 1) * 16000, text=line, speaker=i + 1, final=True)
        for i, line in enumerate([MAT_LINE_1, MAT_LINE_2, "今日例会同步常规进度，无其他变更事项。"])
    ]
    item = dict(
        id=key,
        title="交付会议",
        created=1798516800000,
        turns=turns,
        finished=True,
        people={"1": dict(name="小张", note="不要外发的备注")},
        marks=[dict(id=uuid4().hex, start=0, end=16000, comment="私人评论")],
    )
    (root / (key + ".json")).write_text(json.dumps(item), encoding="utf8")
    import wave

    with wave.open(str(root / (key + ".wav")), "wb") as w:
        w.setparams((1, 2, 16000, 0, "NONE", ""))
        w.writeframes(bytes(96000))
    ctx = browser.new_context(locale="zh-CN")
    page = ctx.new_page()
    page.set_default_timeout(12000)
    try:
        yield page, m7_server["base_url"], key
    finally:
        ctx.close()
        (root / (key + ".wav")).unlink()
        (root / (key + ".json")).unlink()


def test_meeting_to_material_review_receipt(meeting_import):
    page, base, key = meeting_import
    jobs = []
    page.on(
        "request",
        lambda req: (
            jobs.append(req.post_data_json)
            if req.url.endswith("/ai/material/jobs") and req.method == "POST"
            else None
        ),
    )
    page.goto(base + "/meetings")
    page.get_by_role('button',name='历史会议',exact=True).click()
    page.get_by_role('button', name='交付会议').click()
    with page.expect_response("**/session/close") as closing:
        page.get_by_test_id("meeting-import").click()
    assert closing.value.ok
    text = page.get_by_test_id("material-text")
    expect(page).to_have_url(base + "/ai/material")
    draft = text.input_value()
    assert "交付会议" in draft and "小张（说话人 1）" in draft and MAT_QUOTE_1 in draft
    assert "私人评论" not in draft and "不要外发" not in draft
    page.reload()
    expect(text).to_have_value(draft)
    page.get_by_test_id("material-start").click()
    page.get_by_test_id("cancel-analysis").click()
    assert not jobs
    page.get_by_test_id("material-start").click()
    page.get_by_test_id("confirm-analysis").click()
    expect(page.get_by_test_id("review-progress")).to_be_visible(timeout=45000)
    assert len(jobs) == 1 and jobs[0]["text"] == draft and key[:8] in jobs[0]["filename"]
    expect(page.get_by_test_id("material-apply")).to_contain_text("(0)")
    page.locator('.candidate-card[data-status="accepted"]').first.get_by_test_id(
        "decision-accept"
    ).click()
    expect(page.get_by_test_id("material-apply")).to_contain_text("(1)")
    page.get_by_test_id("material-apply").click()
    expect(page.get_by_test_id("material-apply-receipt")).to_contain_text(
        "成功 1 条，失败 0 条", timeout=20000
    )


def test_conflict_deduplication_and_failure(meeting_import):
    page, base, key = meeting_import
    url = base + "/ai/material"
    link = url + "?meeting=" + key
    page.goto(url)
    text = page.get_by_test_id("material-text")
    text.fill("我的草稿")
    page.goto(link)
    page.get_by_text("保留原草稿").click()
    expect(text).to_have_value("我的草稿")
    page.goto(link)
    page.get_by_text("追加到正文").click()
    expect(page).to_have_url(url)
    merged = text.input_value()
    assert merged.startswith("我的草稿") and merged.count(MAT_QUOTE_1) == 1
    page.goto(link)
    expect(page.get_by_text("草稿已包含", exact=False)).to_be_visible()
    expect(text).to_have_value(merged)
    page.goto(url + "?meeting=" + uuid4().hex)
    expect(page.get_by_text("会议转录未导入", exact=False)).to_be_visible()
    page.get_by_text("取消导入").click()
    expect(text).to_have_value(merged)
    text.fill("手工调整后的正文")
    page.goto(link)
    page.get_by_text("替换原草稿").click()
    expect(page).to_have_url(url)
    assert "手工调整" not in text.input_value() and MAT_QUOTE_1 in text.input_value()


def test_failed_job_restores_transcript(meeting_import):
    page, base, key = meeting_import
    page.goto(base + "/ai/material?meeting=" + key)
    expect(page).to_have_url(base + "/ai/material")
    draft = page.get_by_test_id("material-text").input_value()
    page.route(
        "**/api/v2/ai/material/jobs",
        lambda r: r.fulfill(
            json={"data": {"job_id": "simulate-failure", "status": "queued"}, "revision": 1}
        ),
    )
    page.route(
        "**/api/v2/ai/jobs/simulate-failure*",
        lambda r: r.fulfill(
            json={
                "data": {
                    "job_id": "simulate-failure",
                    "status": "failed",
                    "error": {"message": "模拟服务故障"},
                },
                "revision": 1,
            }
        ),
    )
    page.get_by_test_id("material-start").click()
    page.get_by_test_id("confirm-analysis").click()
    page.get_by_role("button", name="恢复正文").click()
    expect(page.get_by_test_id("material-text")).to_have_value(draft)
    page.reload()
    expect(page.get_by_test_id("material-text")).to_have_value(draft)


def test_recover_interrupted_then_import(meeting_import, m7_server):  # noqa: F811
    import wave

    page, base, key = meeting_import
    sample = Path(__file__).resolve().parents[2] / ".runtime/p0-meeting/0-four-speakers-zh.wav"
    if not sample.exists() or not (sample.parent.parent / "models/meeting/speaker.onnx").exists():
        pytest.skip("requires public sample and speech models")
    root = Path(m7_server["state_dir"]) / "meetings" / "board.sqlite3"
    item = json.loads((root / (key + ".json")).read_text())
    item.update(finished=False, recognized=48000)
    (root / (key + ".json")).write_text(json.dumps(item))
    with wave.open(str(sample)) as src, wave.open(str(root / (key + ".wav")), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(bytes(96000) + src.readframes(56000))
    page.goto(base + "/meetings")
    page.get_by_role('button',name='历史会议',exact=True).click()
    page.get_by_role('button', name='交付会议').click()
    page.get_by_role("button", name="补转中断尾段").click()
    expect(page.get_by_text("已补转已保存的尾段", exact=False)).to_be_visible(timeout=15000)
    with page.expect_response("**/session/close") as closing:
        page.get_by_test_id("meeting-import").click()
    assert closing.value.ok
    expect(page).to_have_url(base + "/ai/material")
    text = page.get_by_test_id("material-text").input_value()
    assert "录制中断" in text and "说话人待确认" in text and text.count(MAT_QUOTE_1) == 1


def test_return_from_material_to_same_meeting(meeting_import):
    page, base, key = meeting_import
    page.goto(base + '/meetings')
    page.get_by_role('button',name='历史会议',exact=True).click()
    page.get_by_role('button', name='交付会议').click()
    page.get_by_test_id('meeting-import').click()
    expect(page).to_have_url(base + '/ai/material')
    page.get_by_role('link', name='返回会议记录').click()
    expect(page.get_by_role('heading', name='交付会议')).to_be_visible()
    expect(page.locator('audio')).to_have_attribute('src', '/api/v2/meetings/' + key + '/audio')
