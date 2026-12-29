from pathlib import Path

import pytest
from playwright.sync_api import expect

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / '.runtime/p0-meeting/0-four-speakers-zh.wav'


@pytest.mark.skipif(not SAMPLE.exists() or not (ROOT/'.runtime/models/meeting/speaker.onnx').exists(),
                    reason='requires local P0 models and public Chinese sample')
def test_meeting_record_mark_replay(browser, server):
    # Only a synthetic microphone source. Never request the host's real microphone.
    context = browser.new_context(locale="zh-CN")
    page = context.new_page()
    page.set_default_timeout(18000)
    page.on('pageerror', lambda e: print(e))
    page.on('console', lambda m: print(m.text) if m.type == 'error' else None)
    page.route('**/sample.wav', lambda route: route.fulfill(path=SAMPLE, content_type='audio/wav'))
    page.add_init_script("""navigator.mediaDevices.getUserMedia = async () => {
        if (window.deny) throw new DOMException('denied','NotAllowedError');
        const c = new AudioContext();
        const dest = c.createMediaStreamDestination();
        const src = c.createBufferSource();
        src.buffer = await c.decodeAudioData(await (await fetch('/sample.wav')).arrayBuffer());
        src.connect(dest);
        await c.resume();
        src.start();
        window.fakeTrack = dest.stream.getAudioTracks()[0];
        return dest.stream;
    }""")
    try:
        page.goto(server['base_url'] + '/meetings')
        expect(page.get_by_text('本地模型已就绪')).to_be_visible(timeout=20000)
        for w in (1440,1280,1024,800,390):
            page.set_viewport_size({'width':w, 'height':844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.set_viewport_size({'width':1280, 'height':800})
        page.evaluate('window.deny = true')
        page.get_by_text('测试麦克风').click()
        expect(page.get_by_text('麦克风访问被拒绝',exact=False)).to_be_visible()
        page.evaluate('window.deny = false')
        page.get_by_label('会议名称').fill('四人样本测试')
        page.get_by_text('开始录制',exact=True).click()
        page.get_by_text('结束录制').wait_for()
        expect(page.locator('.scroll article').first).to_be_visible(timeout=12000)
        page.get_by_text('标记最近 10 秒').click()
        page.get_by_label('评论（可选）').fill('复核时间')
        page.get_by_text('保存标记').click()
        expect(page.get_by_text('复核时间')).to_be_visible()
        page.get_by_text('标记发言').first.click()
        page.get_by_text('保存标记').click()
        expect(page.get_by_text('标记与评论 · 2')).to_be_visible()
        page.locator('.scroll article strong').filter(has_text='说话人 2').first.wait_for(timeout=33000)
        page.get_by_text('结束录制').click()
        page.locator('audio').wait_for()
        assert page.evaluate("window.fakeTrack.readyState") == 'ended'
        page.get_by_role('combobox', name='历史录音').wait_for()
        expect(page.locator("audio")).to_have_js_property("readyState", 4)
        page.wait_for_timeout(350)
        page.get_by_role('button', name='回听标记').first.click()
        page.wait_for_timeout(1550)
        assert page.locator('audio').evaluate('el => el.currentTime > 0.1')
        page.get_by_role("button", name="更正说话人").first.click()
        page.get_by_role("combobox", name="更正说话人").click()
        page.get_by_role("option", name="说话人 2",exact=True).click()
        expect(page.locator("article strong").first).to_have_text("说话人 2")
        with page.expect_response('**/session/close') as closing:
            page.locator('.ui-back-link').click()
        assert closing.value.ok
        page.goto(server['base_url']+'/meetings')
        expect(page.get_by_text('本地模型已就绪')).to_be_visible(timeout=15000)
        page.get_by_role('combobox',name='历史录音').click()
        page.get_by_role('option',name='四人样本测试').first.click()
        expect(page.get_by_text('复核时间')).to_be_visible()
        expect(page.locator('article strong').first).to_have_text('说话人 2')
        page.get_by_role('button',name='新建会议').click()
        page.get_by_text('开始录制',exact=True).click()
        page.get_by_text('结束录制').wait_for()
        expect(page.get_by_role('button',name='标记最近 10 秒')).to_be_enabled()
        page.evaluate("window.fakeTrack.dispatchEvent(new Event('ended'))")
        expect(page.get_by_text('麦克风已断开',exact=False)).to_be_visible()
        expect(page.locator('audio')).to_be_visible()
        assert page.evaluate("window.fakeTrack.readyState") == 'ended'
        with page.expect_response('**/session/close') as closing:
            page.locator('.ui-back-link').click()
        assert closing.value.ok
    finally:
        context.close()


@pytest.mark.skipif(not SAMPLE.exists() or not (ROOT/'.runtime/models/meeting/segmentation.onnx').exists(),
                    reason='requires offline model and public Chinese sample')
def test_review_people_and_download(browser, server):
    import json
    import shutil
    from uuid import uuid4

    db = server['db_path']
    root = db.parent.parent / 'meetings' / db.name
    root.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    shutil.copyfile(SAMPLE, root/(key+'.wav'))
    turns = [dict(start=a*16000, end=b*16000, speaker=n, text=text, final=True, manual=manual)
             for a,b,n,text,manual in [(1,5,1,'确认计划',True), (7,10,2,'同意',False),
                                       (22,25,0,'下周推进',False)]]
    marks = [dict(id=uuid4().hex, start=64000, end=144000, comment='确认后再发')]
    (root/(key+'.json')).write_text(json.dumps(dict(id=key, title='会后校正测试', created=100000,
        turns=turns, marks=marks, finished=True)), encoding='utf8')
    ctx = browser.new_context(locale='zh-CN')
    p = ctx.new_page()
    p.set_default_timeout(20000)
    def button(name):
        return p.get_by_role('button', name=name, exact=True)
    try:
        p.goto(server['base_url']+'/meetings')
        expect(p.get_by_text('本地模型已就绪')).to_be_visible()
        p.get_by_role('combobox', name='历史录音').click()
        p.get_by_role('option', name='会后校正测试').click()
        button('会后复核说话人').click()
        p.get_by_role('checkbox',name='建议改为 说话人 1').check(timeout=45000)
        button('采纳所选归属（1）').click()
        expect(p.locator('article strong').nth(2)).to_have_text('说话人 1')
        button('说话人 1').click()
        button('新建干系人').click()
        button('新建并关联').click()
        expect(p.get_by_text('新建干系人需要填写姓名。')).to_be_visible()
        p.get_by_label('姓名', exact=True).fill('测试发言人')
        p.get_by_label('角色或职务').fill('产品经理')
        p.get_by_label('单位或部门').fill('交付部')
        button('新建并关联').click()
        expect(p.get_by_text('测试发言人（说话人 1）',exact=True).first).to_be_visible()
        button('说话人 2').click()
        p.get_by_role('combobox',name='关联干系人').click()
        p.get_by_role('option',name='测试发言人').first.click()
        p.get_by_label('姓名',exact=True).fill('第二位发言人')
        button('保存资料').click()
        expect(p.locator('article strong').nth(1)).to_have_text('第二位发言人（说话人 2）')
        expect(p.locator('article strong').last).to_contain_text('测试发言人（说话人 1）、第二位发言人（说话人 2）')
        with p.expect_download() as download:
            p.get_by_text('导出转录稿（Markdown）').click()
        assert download.value.suggested_filename.endswith('.md')
        text = download.value.path().read_text(encoding='utf8')
        assert all(s in text for s in ['测试发言人','第二位发言人','交付部','产品经理','确认计划','同意','下周推进'])
        assert text.count('确认后再发') == 1
        assert text.count('〔标记 1〕') == 2
        for w in [1440,1280,1024,800,390]:
            p.set_viewport_size({'width':w,'height':844})
            assert p.evaluate("document.documentElement.scrollWidth <= innerWidth")
        with p.expect_response('**/session/close') as closing:
            p.locator('.ui-back-link').click()
        assert closing.value.ok
    finally:
        ctx.close()
