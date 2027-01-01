"""Meeting browser and recorder must never share a write target."""
import json
import wave
from pathlib import Path
from uuid import uuid4

import pytest
from playwright.sync_api import expect


@pytest.fixture
def archive(browser, isolated_server):
    db = isolated_server['db_path']
    root = db.parent.parent / 'meetings' / db.name
    root.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    item = dict(id=key, title='历史样例', created=1704067200000, finished=False, marks=[],
                turns=[dict(start=0, end=16000, text='只读原文', speaker=1, final=True)])
    path = root / (key+'.json')
    path.write_text(json.dumps(item), encoding='utf8')
    with wave.open(str(root / (key+'.wav')), 'wb') as f:
        f.setparams((1, 2, 16000, 0, 'NONE', ''))
        f.writeframes(bytes(64000))
    page = browser.new_page(locale='zh-CN', timezone_id='Asia/Shanghai', viewport={'width': 1280, 'height': 840})
    page.set_default_timeout(10000)
    try:
        yield page, isolated_server['base_url']+'/meetings', path
    finally:
        page.close()
        path.unlink(missing_ok=True)
        path.with_suffix('.wav').unlink(missing_ok=True)


def test_history_controls(archive):
    page, url, path = archive
    leases = []
    page.on('request', lambda req: leases.append(req.url) if req.url.endswith('/session/open') else None)
    page.goto(url)
    expect(page.get_by_role('link', name='返回首页', exact=True)).to_have_attribute('href','/')
    page.get_by_label('会议名称').fill('未完成的准备')
    page.get_by_role('button',name='历史会议',exact=True).click()
    drawer = page.get_by_role('dialog', name='历史会议')
    expect(drawer).to_be_visible()
    page.keyboard.press('Escape')
    expect(drawer).not_to_be_visible()
    expect(page.get_by_role('button',name='历史会议',exact=True)).to_be_focused()
    page.get_by_role('button',name='历史会议',exact=True).click()
    page.get_by_label('搜索会议').fill('找不到的会议')
    page.get_by_text('没有符合条件的会议').wait_for()
    page.get_by_text('清除筛选').click()
    page.get_by_label('会议日期').fill('2024-01-01')
    page.get_by_role('button', name='历史样例').click()
    page.get_by_role('button', name='返回会议准备', exact=True).click()
    expect(page.get_by_label('会议名称')).to_have_value('未完成的准备')
    page.get_by_role('button',name='历史会议',exact=True).click()
    page.get_by_role('button', name='历史样例').click()
    edit = page.get_by_role('button', name='编辑', exact=True)
    expect(page.get_by_text('删除…',exact=True)).to_have_count(0)
    edit.hover()
    expect(page.get_by_role('tooltip')).to_have_text('编辑')
    edit.click()
    page.get_by_label('会议名称').fill('改名后')
    page.get_by_label('会议备注（仅本地）').fill('本地内容')
    page.get_by_text('保存资料').click()
    expect(page.get_by_role('heading',name='改名后')).to_be_visible()
    page.get_by_role('combobox', name='倍速').click()
    page.get_by_role('option', name='1.5×',exact=True).click()
    expect(page.locator('audio')).to_have_js_property('playbackRate',1.5)
    with page.expect_download() as wav:
        page.get_by_text('下载录音').click()
    assert wav.value.suggested_filename.endswith('.wav')
    edit.click()
    page.get_by_label('会议名称').fill('保留的草稿')
    page.get_by_text('删除…',exact=True).click()
    page.get_by_text('仅删除录音',exact=True).click()
    page.keyboard.press('Escape')
    expect(page.get_by_role('alertdialog')).to_have_count(0)
    assert path.with_suffix('.wav').exists()
    expect(page.get_by_label('会议名称')).to_have_value('保留的草稿')
    page.get_by_label('会议名称').fill('改名后')
    page.get_by_text('删除…',exact=True).click()
    page.get_by_text('仅删除录音',exact=True).click()
    page.get_by_text('放弃补转并删除录音').click()
    expect(page.locator('audio')).to_have_count(0)
    expect(page.get_by_text('只读原文')).to_be_visible()
    assert not path.with_suffix('.wav').exists()
    page.reload()
    expect(page.get_by_role('heading',name='改名后')).to_be_visible()
    expect(page.get_by_text('本地内容')).to_be_visible()
    expect(page.get_by_role('button',name='回听',exact=True)).to_have_count(0)
    edit.click()
    page.get_by_text('删除…',exact=True).click()
    page.get_by_text('删除整场会议',exact=True).click()
    page.get_by_text('确认删除整场会议').click()
    expect(page.get_by_role('button', name='开始录制')).to_be_visible()
    assert not path.exists() and not leases


@pytest.mark.skipif(not (Path(__file__).resolve().parents[2] /
                        '.runtime/models/meeting/speaker.onnx').exists(), reason='requires offline model')
@pytest.mark.parametrize('failure', ['none', 'before_commit', 'after_commit'])
def test_record_while_browsing(archive, failure):
    page, url, path = archive
    original = path.read_bytes()
    existing = set(path.parent.glob('*.json'))
    finishes = []

    def respond(route):
        finishes.append(route.request.url)
        if len(finishes) == 1 and failure != 'none':
            if failure == 'after_commit':
                assert route.fetch().ok
            route.abort()
        else:
            route.continue_()

    page.route('**/audio?offset=*&finish=true', respond)
    page.add_init_script("""navigator.mediaDevices.getUserMedia=async()=>{
      const ctx=new AudioContext(), osc=ctx.createOscillator(), dest=ctx.createMediaStreamDestination();
      osc.connect(dest);osc.start();window.testSource=osc;return dest.stream;
    }""")
    page.goto(url)
    page.get_by_label('会议名称').fill('本场录制')
    page.get_by_text('开始录制').click()
    page.get_by_text('查阅历史').wait_for(timeout=30000)
    if failure == 'after_commit':
        page.route('**/api/v2/meetings', lambda r: r.fulfill(
            status=500, json={'error': {'message': '历史列表加载失败'}}), times=1)
    page.get_by_text('查阅历史').click()
    if failure == 'after_commit':
        page.get_by_text('历史列表加载失败',exact=False).wait_for()
        page.get_by_role('button', name='重试').click()
        expect(page.get_by_text('历史列表加载失败',exact=False)).to_have_count(0)
    page.get_by_role('button',name='历史样例').click()
    page.get_by_text('只读原文').wait_for()
    expect(page.locator('audio')).to_have_count(0)
    expect(page.get_by_role('button',name='回听',exact=True)).to_have_count(0)
    page.get_by_role('dialog').get_by_text('标记最近 10 秒').click()
    page.get_by_role('dialog').get_by_text('标记最近 10 秒').wait_for()
    expect(page.get_by_role('dialog').get_by_text('标记最近 10 秒')).to_be_enabled()
    before = page.locator('.drawer-live .elapsed').inner_text()
    expect(page.locator('.drawer-live .elapsed')).not_to_have_text(before)
    page.get_by_role('dialog').get_by_text('结束录制').click()
    page.get_by_text('会议已结束 · 录音已保存').wait_for()
    expect(page.get_by_role('heading',name='本场录制')).to_be_visible()
    expect(page.get_by_text('标记与评论 · 1')).to_be_visible()
    assert original == path.read_bytes()
    assert len(finishes) == (2 if failure == 'before_commit' else 1)
    [new_file] = set(path.parent.glob('*.json')) - existing
    saved = json.loads(new_file.read_text())
    assert saved['finished'] and saved['length'] > saved['marks'][0]['end']
    with wave.open(str(path.parent/(saved['id']+'.wav'))) as f:
        assert f.getnframes() == saved['length']


@pytest.mark.skipif(not (Path(__file__).resolve().parents[2] /
                        '.runtime/models/meeting/speaker.onnx').exists(), reason='requires offline model')
def test_first_visit_test_record_and_reopen(browser, isolated_server):
    page = browser.new_page(locale='zh-CN', viewport={'width': 390, 'height': 780})
    page.set_default_timeout(15000)
    page.add_init_script("""navigator.mediaDevices.getUserMedia=async()=>{
      const c=new AudioContext(), osc=c.createOscillator(), dest=c.createMediaStreamDestination();
      osc.connect(dest);osc.start();window.source=osc;
      window.tracks=(window.tracks||[]).concat(dest.stream.getAudioTracks());return dest.stream;
    }""")
    def button(label):
        return page.get_by_role('button', name=label, exact=True)
    try:
        page.goto(isolated_server['base_url']+'/meetings')
        expect(page.get_by_role('status').filter(has_text='会议准备')).to_be_visible()
        expect(button('历史会议')).to_be_visible()
        button('测试麦克风').click()
        expect(page.get_by_text('已检测到声音',exact=True)).to_be_visible()
        page.get_by_label('会议名称').fill('首次试录')
        button('开始录制').click()
        expect(button('标记最近 10 秒')).to_be_enabled(timeout=30000)
        assert page.evaluate("window.tracks.map(t=>t.readyState)") == ['ended','live']
        button('标记最近 10 秒').click()
        expect(page.get_by_text('时间标记已保存')).to_be_visible()
        page.get_by_label('评论（可选）').fill('待处理')
        expect(page.get_by_text('评论尚未保存')).to_be_visible()
        button('保存评论').click()
        expect(page.get_by_text('待处理')).to_be_visible()
        button('结束录制').click()
        expect(page.get_by_text('会议已结束 · 录音已保存')).to_be_visible()
        expect(page.get_by_role('heading',name='说话人资料')).to_have_count(0)
        button('会议操作').click()
        expect(page.get_by_text('导出转录稿')).to_be_visible()
        button('准备下一场会议').click()
        page.get_by_label('会议名称').fill('待开会议')
        button('历史会议').click()
        page.get_by_role('button',name='首次试录').click()
        expect(page.get_by_role('heading',name='首次试录')).to_be_visible()
        expect(page.locator('.tools .stage')).to_have_count(0)
        button('会议操作').click()
        expect(page.get_by_text('待处理')).to_be_visible()
        button('返回会议准备').click()
        expect(page.get_by_label('会议名称')).to_have_value('待开会议')
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
    finally:
        page.close()


def test_long_transcript(archive):
    page, url, path = archive
    item = json.loads(path.read_text())
    item.update(finished=True, length=3600 * 64000, turns=[
        dict(start=i*64000, end=(i+1)*64000, speaker=i%4+1, final=True,
             text=f'发言第{i}段。' + ('核对方案' if i in (900, 3100) else '') + '测试不同长度的转录文字。'*(i%6+1))
        for i in range(3600)
    ])
    path.write_text(json.dumps(item, ensure_ascii=False))
    requests = []
    page.on('request', lambda req: requests.append(req.url) if req.url.endswith('/meetings/'+item['id']) else None)
    page.goto(url+'/review/'+item['id'])
    box = page.get_by_role('region', name='发言列表')
    expect(box.get_by_text('发言第0段。', exact=False)).to_be_in_viewport()
    assert box.locator('article').count() < 40
    search = page.get_by_role('button', name='查找', exact=True)
    expect(search).to_have_text('')
    expect(search.locator('svg')).to_be_visible()
    search.hover()
    expect(page.get_by_role('tooltip')).to_have_text('查找')
    search.press('Enter')
    expect(page.get_by_label('查找发言')).to_be_focused()
    page.get_by_label('查找发言').fill('核对方案')
    expect(box.get_by_text('发言第900段。', exact=False)).to_be_in_viewport()
    page.get_by_role('button', name='下一段').click()
    expect(box.get_by_text('发言第3100段。', exact=False)).to_be_in_viewport()
    page.get_by_role('button', name='上一段').click()
    expect(box.get_by_text('发言第900段。', exact=False)).to_be_in_viewport()
    page.get_by_role('button', name='关闭查找').click()
    page.set_viewport_size(dict(width=390, height=844))
    box.evaluate('el => { el.scrollTop = el.scrollHeight }')
    expect(box.get_by_text('发言第3599段。', exact=False)).to_be_in_viewport()
    assert box.locator('article').count() < 40
    assert len(requests) == 1
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')


def test_virtual_transcript_playback_and_export(archive):
    page, url, path = archive
    item = json.loads(path.read_text())
    item.update(finished=True, length=16000*60, turns=[
        dict(start=i*6400, end=(i+1)*6400, speaker=1, final=True, text=f'第{i+1}条测试发言')
        for i in range(150)
    ])
    path.write_text(json.dumps(item, ensure_ascii=False))
    with wave.open(str(path.with_suffix('.wav')), 'wb') as audio:
        audio.setparams((1, 2, 16000, 0, 'NONE', ''))
        audio.writeframes(bytes(2*item['length']))
    page.goto(url+'/review/'+item['id'])
    expect(page.get_by_text('第1条测试发言', exact=True)).to_be_visible()
    expect(page.get_by_text('第126条测试发言', exact=True)).to_have_count(0)
    expect(page.locator('audio')).to_have_js_property('duration', 60)
    audio = page.locator('audio')
    timeline = page.get_by_role('slider', name='播放进度')
    expect(timeline).to_be_enabled()
    rect = timeline.bounding_box()
    page.mouse.move(rect['x']+8, rect['y']+rect['height']/2)
    page.mouse.down()
    page.mouse.move(rect['x']+rect['width']/2, rect['y']+rect['height']/2, steps=5)
    page.mouse.up()
    assert abs(audio.evaluate('el => el.currentTime')-30) < 1
    timeline.press('Home')
    timeline.press('ArrowRight')
    expect(audio).to_have_js_property('currentTime', 1)
    page.get_by_role('button',name='播放录音').click()
    expect(audio).to_have_js_property('paused',False)
    page.get_by_role('button',name='暂停录音').click()
    expect(audio).to_have_js_property('paused',True)
    page.get_by_role('button',name='音量').click()
    page.get_by_role('slider',name='播放音量').fill('0.5')
    expect(audio).to_have_js_property('volume',0.5)
    page.get_by_role('button',name='静音',exact=True).click()
    expect(audio).to_have_js_property('muted',True)
    page.get_by_role('button',name='取消静音').click()
    expect(audio).to_have_js_property('muted',False)
    page.keyboard.press('Escape')
    timeline.fill('50.1')
    active = page.locator('.transcript article.active')
    expect(active).to_contain_text('第126条测试发言')
    expect(active).to_be_in_viewport()
    page.get_by_role('tab',name='会议纪要').click()
    page.get_by_role('tab',name='转录文字').click()
    expect(active).to_be_in_viewport()
    with page.expect_download() as download:
        page.get_by_text('导出转录稿',exact=True).click()
    text = download.value.path().read_text()
    assert text.count('条测试发言') == 150
