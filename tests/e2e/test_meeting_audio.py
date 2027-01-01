"""Recorded files enter the same local meeting workflow without microphone access."""
import json
import re
import wave
from pathlib import Path

import pytest
from playwright.sync_api import expect

RUNTIME = Path(__file__).resolve().parents[2] / '.runtime'
SAMPLE = RUNTIME / 'p0-meeting/0-four-speakers-zh.wav'


@pytest.fixture
def import_page(browser, isolated_server):
    page = browser.new_page(locale='zh-CN', timezone_id='Asia/Shanghai')
    page.set_default_timeout(15000)
    page.add_init_script("""window.micCalls=0;
        navigator.mediaDevices.getUserMedia=async()=>{window.micCalls++;throw Error('unexpected capture')};""")
    errors = []
    page.on('pageerror', lambda exc: errors.append(str(exc)))
    try:
        page.goto(isolated_server['base_url']+'/meetings')
        page.get_by_role('button', name='导入录音', exact=True).click()
        yield page
        assert page.evaluate('window.micCalls') == 0
        assert not errors
    finally:
        page.close()


def test_invalid_audio(import_page):
    p = import_page
    calls = []
    p.on('request', lambda r: calls.append(r.url) if r.url.endswith(('/import', '/session/open')) else None)
    for data in (b'', b'not a recording'):
        p.get_by_label('录音文件').set_input_files(dict(name='损坏.wav', mimeType='audio/wav', buffer=data))
        if not data:
            expect(p.get_by_text('录音文件为空', exact=False)).to_be_visible()
            expect(p.get_by_role('button', name='导入并转写')).to_be_disabled()
        else:
            p.get_by_role('button', name='导入并转写').click()
            expect(p.get_by_text('无法读取这份录音', exact=False)).to_be_visible()
    assert not calls


@pytest.mark.skipif(not SAMPLE.exists() or not (RUNTIME/'models/meeting/speaker.onnx').exists(),
                    reason='requires local speech model and public sample')
def test_existing_recording_workflow(import_page, isolated_server):
    p = import_page
    db = isolated_server['db_path']
    root = db.parent.parent / 'meetings' / db.name
    def button(text):
        return p.get_by_role('button', name=text, exact=True)
    p.get_by_label('录音文件').set_input_files(SAMPLE)
    expect(p.get_by_label('会议名称')).to_have_value(SAMPLE.stem)
    p.get_by_label('会议名称').fill('文件导入验收')
    p.get_by_label('会议时间（选填', exact=False).fill('2024-01-01T08:00')
    for width in (390,1280):
        p.set_viewport_size(dict(width=width,height=830))
        assert p.evaluate('document.documentElement.scrollWidth<=innerWidth')
    button('导入并转写').click()
    button('暂停转写').click(timeout=30000)
    button('继续转写').wait_for()
    [path] = [f for f in root.glob('*.json') if json.loads(f.read_text())['title']=='文件导入验收']
    paused = json.loads(path.read_text())
    assert not paused['finished'] and paused['length'] > paused['recognized']
    assert paused['created'] == 1704067200000
    progress = p.get_by_role('progressbar',name='已保存转写进度')
    expect(progress).to_have_attribute('value',str(paused['recognized']))
    expect(p.locator('.meeting-meta time')).to_have_text('2024/01/01 08:00')
    expect(p.locator('.meeting-meta')).to_contain_text('会议时间')
    expect(p.locator('.meeting-tags .ui-tag')).to_have_text('导入录音')
    expect(p.locator('.meeting-tags .ui-badge')).to_have_text('转写已暂停')
    p.set_viewport_size(dict(width=390,height=800))
    p.reload()
    expect(p.get_by_role('heading',name='文件导入验收')).to_be_visible()
    expect(progress).to_have_attribute('value',str(paused['recognized']))
    expect(button('继续转写')).to_be_in_viewport()
    assert p.evaluate('document.documentElement.scrollWidth<=innerWidth')
    p.set_viewport_size(dict(width=1280,height=830))
    button('继续转写').click()
    p.get_by_text('录音已导入 · 转写完成').wait_for(timeout=60000)
    expect(p.locator('.meeting-tags .ui-badge')).to_have_text('已转写')
    expect(p.locator('.meeting-tags .duration')).to_contain_text('00:56')
    item = json.loads(path.read_text())
    assert item['finished'] and item['source']=='import' and item['length']==item['recognized']
    assert item['turns'][:len(paused['turns'])]==paused['turns']
    assert len({t['speaker'] for t in item['turns']} - {0})>=2
    assert all(t['start'] < t['end'] <= item['length'] for t in item['turns'])
    assert all(a['end'] <= b['start'] for a,b in zip(item['turns'],item['turns'][1:]))
    with wave.open(str(SAMPLE)) as original, wave.open(str(path.with_suffix('.wav'))) as saved:
        assert saved.getnframes()==original.getnframes()==item['length']
        assert saved.getnchannels()==1 and saved.getframerate()==16000
    button('回听').first.click()
    expect(p.locator('audio')).to_have_js_property('paused',False)
    button('标记发言').first.click()
    p.get_by_label('评论（可选）').fill('导入的时间标记')
    button('保存标记').click()
    expect(p.get_by_text('导入的时间标记')).to_be_visible()
    with p.expect_download() as download:
        p.get_by_text('导出转录稿').click()
    text = download.value.path().read_text(encoding='utf8')
    assert '导入的时间标记' in text and '2024-01-01 08:00:00' in text
    expect(button('复合说话人')).to_be_enabled()
    p.get_by_role('tab',name='会议纪要').click()
    button('会议纪要与分析').click()
    popup = p.get_by_role('dialog', name='生成会议纪要与分析？')
    expect(popup.get_by_role('button',name='同意外发并生成')).to_be_enabled()
    expect(popup).not_to_contain_text('api.deepseek.com')
    expect(popup).not_to_contain_text('发言原文')
    popup.get_by_role('button',name='取消').click()
    p.get_by_test_id('meeting-import').click()
    expect(p.get_by_test_id('material-text')).to_have_value(re.compile('.*文件导入验收.*', re.S))
    assert item['turns'][0]['text'] in p.get_by_test_id('material-text').input_value()
    p.get_by_role('link',name='返回会议记录').click()
    expect(p.get_by_role('heading',name='文件导入验收')).to_be_visible()


@pytest.mark.skipif(not (RUNTIME/'models/meeting/speaker.onnx').exists(), reason='requires local speech model')
def test_stereo_file_over_body_limit(import_page, tmp_path):
    # 75 seconds at 44.1 kHz stereo exceeds the server's single-request limit.
    source = tmp_path / '双声道测试.wav'
    with wave.open(str(source),'wb') as out:
        out.setparams((2, 2, 44100, 0, 'NONE', ''))
        out.writeframes(bytes(44100*4*75))
    page = import_page
    offsets = []
    page.on('request',lambda req: offsets.append(req.url.split('offset=')[-1]) if '/upload?offset=' in req.url else None)
    page.get_by_label('录音文件').set_input_files(source)
    page.get_by_role('button', name='导入并转写').click()
    page.get_by_text('录音已导入 · 转写完成').wait_for(timeout=60000)
    expect(page.locator('.meeting-meta')).to_contain_text('导入时间')
    expect(page.locator('.meeting-tags .duration')).to_contain_text('01:15')
    assert offsets==['0',str(1024*1024)]
    expect(page.get_by_text('未识别到发言，无法生成纪要',exact=False)).to_be_visible()
    with page.expect_download() as result:
        page.get_by_text('下载录音').click()
    with wave.open(str(result.value.path())) as audio:
        assert (audio.getnframes(),audio.getframerate(),audio.getnchannels())==(75*16000,16000,1)
    with page.expect_download() as transcript:
        page.get_by_text('导出转录稿').click()
    assert '录音导入时间' in transcript.value.path().read_text(encoding='utf8')


@pytest.mark.skipif(not SAMPLE.exists() or not (RUNTIME/'models/meeting/speaker.onnx').exists(),
                    reason='requires local speech model and public sample')
@pytest.mark.parametrize('failure', ['before_upload','after_upload','during_transcription'])
def test_recover_import_without_duplicates(import_page, isolated_server, failure):
    p = import_page
    db = isolated_server['db_path']
    root = db.parent.parent/'meetings'/db.name
    previous = set(root.glob('*.json'))
    jobs = []
    p.on('request', lambda req: jobs.append(req.url) if req.url.endswith('/meetings/import') else None)

    def lose_response(route):
        if failure != 'before_upload':
            assert route.fetch().ok
        if failure == 'after_upload':
            p.route(re.compile(r'.*/meetings/[0-9a-f]{32}$'),lambda r:r.abort(),times=1)
        route.abort()

    pattern = '**/transcribe?offset=0' if failure=='during_transcription' else '**/upload?offset=0'
    p.route(pattern,lose_response,times=1)
    p.get_by_label('录音文件').set_input_files(SAMPLE)
    p.get_by_label('会议名称').fill(failure)
    start = p.get_by_role('button',name='导入并转写')
    start.click()
    if failure=='before_upload':
        expect(p.get_by_text('尚未保存完整音频',exact=False)).to_be_visible(timeout=30000)
        assert set(root.glob('*.json')) == previous
        assert not list(root.glob('*.upload'))
        expect(start).to_be_enabled()
        return
    if failure=='after_upload':
        verify=p.get_by_role('button',name='重新核对')
        expect(verify).to_be_visible(timeout=30000)
        expect(start).not_to_be_visible()
        verify.click()
    resume=p.get_by_role('button',name='继续转写',exact=True)
    expect(resume).to_be_visible(timeout=30000)
    [path] = set(root.glob('*.json')) - previous
    saved = json.loads(path.read_text())
    if failure=='during_transcription':
        expect(p.locator('.stage')).to_have_text('转写中断')
        expect(p.get_by_text('连接中断或请求超时',exact=False)).to_be_visible()
        assert saved['recognized']>0
    expect(p.get_by_role('progressbar',name='已保存转写进度')).to_have_attribute('value',str(saved['recognized']))
    resume.click()
    p.get_by_text('录音已导入 · 转写完成').wait_for(timeout=60000)
    final=json.loads(path.read_text())
    assert len(jobs)==1 and set(root.glob('*.json'))-previous=={path}
    assert final['finished'] and final['recognized']==final['length']
    assert final['turns'][:len(saved['turns'])]==saved['turns']
    assert len({t['start'] for t in final['turns']})==len(final['turns'])
    assert p.evaluate("sessionStorage.getItem('meeting-import-incomplete')") is None
