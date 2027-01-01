from pathlib import Path

import pytest
from playwright.sync_api import expect

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = ROOT / '.runtime/p0-meeting/0-four-speakers-zh.wav'


def test_meeting_model_feedback(browser, server):
    page = browser.new_page(locale="zh-CN")
    start = page.get_by_role('button', name='开始录制')
    loading = page.get_by_text('正在加载本地模型…')

    def fail_open(route):
        expect(loading).to_be_visible()
        expect(start).to_be_disabled()
        route.fulfill(status=500, json={'error': {'message': '模型加载失败'}})

    page.route('**/session/open', lambda route: route.fulfill(json={}))
    page.route('**/session/open', fail_open, times=1)
    try:
        page.goto(server['base_url'] + '/meetings')
        expect(start).to_be_enabled()
        start.click()
        expect(page.get_by_role('alert')).to_contain_text('模型加载失败')
        expect(loading).to_have_count(0)
        expect(start).to_be_disabled()
        page.get_by_role('button', name='重新加载').click()
        expect(start).to_be_enabled()
        expect(loading).to_have_count(0)
        expect(page.get_by_role('alert')).to_have_count(0)
        expect(page.get_by_text('本地模型已就绪')).to_have_count(0)
        expect(page.get_by_text('模型初步分人，结束后可更正')).to_have_count(0)
    finally:
        page.close()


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
        expect(page.get_by_role('button', name='开始录制')).to_be_enabled(timeout=20000)
        for w in (1440,1280,1024,800,390):
            page.set_viewport_size({'width':w, 'height':844})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
        page.set_viewport_size({'width':1280, 'height':800})
        page.evaluate('window.deny = true')
        page.get_by_role('button',name='测试麦克风',exact=True).click()
        expect(page.get_by_text('麦克风访问被拒绝',exact=False)).to_be_visible()
        page.evaluate('window.deny = false')
        page.get_by_label('会议名称').fill('四人样本测试')
        expect(page.get_by_role('button', name='智能降噪')).to_have_count(0)
        expect(page.get_by_role('button', name='高级转写')).to_have_count(0)
        page.get_by_text('开始录制',exact=True).click()
        page.get_by_text('结束录制').wait_for()
        assert '/meetings/live/' in page.url
        expect(page.locator('.scroll article').first).to_be_visible(timeout=12000)
        page.get_by_text('标记最近 10 秒').click()
        page.get_by_label('评论（可选）').fill('复核时间')
        page.get_by_text('保存评论').click()
        expect(page.get_by_text('复核时间')).to_be_visible()
        page.get_by_role('button',name='标记发言').first.click()
        page.get_by_text('保存标记').click()
        expect(page.get_by_text('标记与评论 · 2')).to_be_visible()
        page.locator('.scroll article strong').filter(has_text='说话人 2').first.wait_for(timeout=33000)
        page.get_by_text('结束录制').click()
        page.get_by_role('slider', name='播放进度').wait_for()
        assert page.evaluate("window.fakeTrack.readyState") == 'ended'
        expect(page.get_by_role('heading', name='会后处理')).to_be_visible()
        assert '/meetings/review/' in page.url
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
        expect(page.get_by_role('button', name='开始录制')).to_be_enabled(timeout=15000)
        page.get_by_role('button',name='历史会议',exact=True).click()
        page.get_by_role('button', name='四人样本测试').first.click()
        expect(page.get_by_text('复核时间')).to_be_visible()
        expect(page.locator('article strong').first).to_have_text('说话人 2')
        page.get_by_role('button',name='返回会议准备').click()
        page.get_by_text('开始录制',exact=True).click()
        page.get_by_text('结束录制').wait_for()
        expect(page.get_by_role('button',name='标记最近 10 秒')).to_be_enabled()
        page.evaluate("window.fakeTrack.dispatchEvent(new Event('ended'))")
        expect(page.get_by_text('麦克风已断开',exact=False)).to_be_visible()
        expect(page.get_by_role('slider', name='播放进度')).to_be_visible()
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
        expect(button('开始录制')).to_be_enabled()
        p.get_by_role('button',name='历史会议',exact=True).click()
        p.get_by_role('button', name='会后校正测试').click()
        group = p.get_by_role('group', name='会后操作')
        expect(group.locator('button,a')).to_have_text([
            '智能降噪', '高级转写', '导入项目资料', '导出转录稿', '下载录音', '会议纪要与分析'])
        expect(group.locator('svg')).to_have_count(6)
        for width, height in [(1440,900), (1024,768), (800,600), (390,844), (1280,800)]:
            p.set_viewport_size(dict(width=width, height=height))
            if width == 800:
                button('会议操作').click()
            # Measure the two-column action grid and its icons in the same frame.
            p.evaluate("() => new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
            bounds = p.evaluate("""() => {
                const rect = el => el.getBoundingClientRect().toJSON();
                const title = [...document.querySelectorAll('h2')].find(el => el.textContent==='发言记录');
                return {player:rect(document.querySelector('.playback')), group:rect(document.querySelector('.handoff')),
                        timeline:rect(document.querySelector('.timeline')), controls:rect(document.querySelector('.transport')),
                        actions:[...document.querySelectorAll('.handoff .ui-btn')].map(rect),
                        icons:[...document.querySelectorAll('.handoff svg')].map(rect),
                        title:rect(title), search:rect(title.parentElement.querySelector('[aria-label="查找"]')),
                        review:rect(title.parentElement.querySelector(':scope > button')),
                        overflow:document.documentElement.scrollWidth - innerWidth};
            }""")
            assert abs(bounds['timeline']['width'] - bounds['player']['width']) < 1
            assert bounds['controls']['top'] >= bounds['timeline']['bottom']
            assert bounds['group']['top'] >= bounds['player']['bottom'], (width, bounds)
            actions = bounds['actions']
            assert len(actions) == len(bounds['icons']) == 6
            for n, action in enumerate(actions):
                assert action['width'] > 0 and abs(action['width'] - actions[0]['width']) < 1
                assert action['height'] == actions[0]['height']
                assert action['left'] == actions[n % 2]['left']
                assert action['top'] == actions[n // 2 * 2]['top']
                assert bounds['icons'][n]['left'] == bounds['icons'][n % 2]['left']
            assert actions[2]['top'] > actions[0]['bottom'] and actions[4]['top'] > actions[2]['bottom']
            title, review = bounds['title'], bounds['review']
            search = bounds['search']
            assert title['right'] <= search['left'] < search['right'] <= review['left'], (width, bounds)
            assert abs(search['y'] + search['height']/2 - title['y'] - title['height']/2) < 2, (width, bounds)
            assert abs(review['y'] + review['height']/2 - title['y'] - title['height']/2) < 2, (width, bounds)
            assert bounds['overflow'] <= 0, (width, bounds)
        button('复合说话人').click()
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
        expect(button('说话人 1 · 测试发言人')).to_be_visible()
        expect(p.locator('article strong').first).to_have_text('说话人 1 · 测试发言人')
        button('说话人 2').click()
        contact = p.get_by_role('combobox',name='关联干系人')
        contact.click()
        option = p.get_by_role('option',name='测试发言人').first
        expect(option).to_contain_text('产品经理')
        option.click()
        expect(contact.locator('span').first).to_have_text('测试发言人')
        expect(p.get_by_label('角色或职务')).to_have_value('产品经理')
        p.get_by_label('姓名',exact=True).fill('第二位发言人')
        expect(contact.locator('span').first).to_have_text('测试发言人')
        button('保存资料').click()
        expect(button('说话人 2 · 测试发言人')).to_be_visible()
        expect(p.locator('article strong').nth(1)).to_have_text('说话人 2 · 测试发言人')
        expect(p.locator('.annotation strong').last).to_contain_text('说话人 1 · 测试发言人、说话人 2 · 测试发言人')
        with p.expect_download() as download:
            p.get_by_text('导出转录稿').click()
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


def test_mic_permission_on_open(browser, server):
    context = browser.new_context(locale='zh-CN')
    page = context.new_page()
    page.route('**/api/v2/meetings/session/*', lambda route: route.fulfill(json={}))
    page.add_init_script("""
        window.calls = window.stopped = 0;
        navigator.mediaDevices.enumerateDevices = async () => window.granted ? [
            {kind:'audioinput', deviceId:'default', label:'系统默认'},
            {kind:'audioinput', deviceId:'usb', label:'无线麦克风'},
            {kind:'audioinput', deviceId:'internal', label:'内置麦克风'}
        ] : [{kind:'audioinput', deviceId:'', label:''}];
        navigator.mediaDevices.getUserMedia = async () => {
            window.calls++;
            if (window.calls === 1) throw new DOMException('denied','NotAllowedError');
            if (window.calls === 2) throw new DOMException('missing','NotFoundError');
            await new Promise(resolve => window.allowMic = resolve);
            window.granted = true;
            return {getTracks: () => [{stop: () => window.stopped++}]};
        };
    """)
    try:
        page.goto(server['base_url'] + '/meetings')
        mic = page.get_by_role('combobox', name='麦克风')
        expect(page.get_by_text('麦克风尚未授权', exact=False)).to_be_visible()
        assert page.evaluate('window.calls') == 0
        mic.click()
        expect(page.get_by_text('麦克风访问被拒绝', exact=False)).to_be_visible()
        mic.press('Escape')
        expect(mic).to_be_focused()
        mic.press('ArrowDown')
        expect(page.get_by_text('麦克风不可用', exact=False)).to_be_visible()
        mic.press('Escape')
        mic.press('Enter')
        expect(page.get_by_text('正在请求麦克风权限', exact=False)).to_be_visible()
        expect(page.get_by_role('button', name='测试麦克风')).to_be_disabled()
        mic.press('Escape')
        mic.click()
        page.evaluate('window.allowMic()')
        expect(page.get_by_role('option')).to_have_count(3)
        assert page.evaluate('window.stopped') == 1
        mic.press('ArrowDown')
        mic.press('Enter')
        expect(mic).to_contain_text('无线麦克风')
        mic.click()
        page.get_by_role('option', name='内置麦克风').click()
        assert page.evaluate('window.calls') == 3
        expect(page.get_by_text('麦克风尚未授权', exact=False)).to_have_count(0)
    finally:
        context.close()
