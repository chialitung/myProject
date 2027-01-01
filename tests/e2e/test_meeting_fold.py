"""Deterministic UI check for folded whole-turn drops in the advanced transcript."""
from uuid import uuid4

from playwright.sync_api import expect

from app.modules.meetings import service


def test_folded_turn_display_and_export(browser, isolated_server):
    db = isolated_server['db_path']
    root = db.parent.parent / 'meetings' / db.name
    root.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    turns = [
        dict(start=0, end=5000, text='呃，接口明天上线。', speaker=1),
        dict(start=6000, end=7000, text='嗯。', speaker=2),
        dict(start=90000, end=92000, text='后端周五联调完成。', speaker=1),
    ]
    item = dict(id=key, title='高级转写折叠验收', created=1, length=93000, finished=True,
                marks=[], turns=turns, clean_text={'0': '接口明天上线。', '6000': ''})
    service.save(root, item)
    service.append_audio(root / (key + '.wav'), 0, b'\x00\x00' * 93000)

    p = browser.new_page(locale='zh-CN')
    p.set_default_timeout(15000)
    errors = []
    p.on('pageerror', lambda e: errors.append(str(e)))
    try:
        p.goto(isolated_server['base_url'] + '/meetings')
        p.get_by_role('button', name='历史会议', exact=True).click()
        p.get_by_role('button', name=item['title']).first.click()

        # Default remains original transcript after reopening.
        switch = p.get_by_role('switch', name='使用高级转写稿')
        expect(switch).to_be_visible()
        expect(switch).not_to_be_checked()
        expect(p.locator('article', has_text='嗯。').locator('p')).to_have_text('嗯。')

        switch.click()
        expect(switch).to_be_checked()
        expect(p.get_by_text('已清理 1 段发言中的口头语，折叠 1 段无意义短句')).to_be_visible()
        expect(p.get_by_text('接口明天上线。', exact=True)).to_be_visible()

        toggle = p.get_by_role('button', name='已折叠无意义发言：嗯。')
        expect(toggle).to_be_visible()
        expect(toggle).to_have_attribute('aria-expanded', 'false')
        assert toggle.evaluate("""el => {
            const probe = document.createElement('span');
            probe.style.color = getComputedStyle(document.documentElement).getPropertyValue('--muted');
            document.body.appendChild(probe);
            const expected = getComputedStyle(probe).color;
            probe.remove();
            return getComputedStyle(el).opacity === '1' && getComputedStyle(el).color === expected;
        }""")

        # Keyboard expand shows original words in muted text without overlapping next row.
        toggle.focus()
        toggle.press('Enter')
        expanded_toggle = p.get_by_role('button', name='收起无意义发言')
        expect(expanded_toggle).to_have_attribute('aria-expanded', 'true')
        body = p.locator('p.dropped-text')
        expect(body).to_be_visible()
        expect(body).to_have_text('嗯。')
        boxes = p.evaluate("""() => {
            const rows = [...document.querySelectorAll('.transcript .turn')];
            return rows.map(el => { const r = el.getBoundingClientRect(); return [r.top, r.bottom]; });
        }""")
        for (_, bottom), (top, _) in zip(boxes, boxes[1:]):
            assert top >= bottom - 1

        for width in (390, 800, 1280, 1440):
            p.set_viewport_size({'width': width, 'height': 850})
            assert p.evaluate('document.documentElement.scrollWidth <= innerWidth')

        # Switching back restores full original text and hides fold controls.
        switch.click()
        expect(switch).not_to_be_checked()
        expect(p.get_by_role('button', name='已折叠无意义发言：嗯。')).to_have_count(0)
        expect(p.locator('article', has_text='嗯。').locator('p')).to_have_text('嗯。')

        # Export advanced Markdown omits folded whole turns, keeps cleaned and normal turns.
        switch.click()
        with p.expect_download() as download:
            p.get_by_role('link', name='导出高级转写稿').click()
        text = download.value.path().read_text(encoding='utf-8')
        assert '接口明天上线。' in text
        assert '后端周五联调完成。' in text
        assert '嗯。' not in text
        assert '呃，' not in text
        assert not errors
    finally:
        p.close()
