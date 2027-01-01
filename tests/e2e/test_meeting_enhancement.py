"""Explicit local-only acceptance with synthetic text and a public WAV."""
import json
import os
import shutil
import wave
from pathlib import Path
from uuid import uuid4

import pytest
from playwright.sync_api import expect

RUNTIME = Path(__file__).resolve().parents[2]/'.runtime'


@pytest.mark.skipif(os.environ.get('TM_BOARD2_TEST_MEETING_OLLAMA') != '1',
                    reason='opt in to installed Ollama, GTCRN and public WAV')
def test_after_meeting(browser, isolated_server):
    db = isolated_server['db_path']
    root = db.parent.parent/'meetings'/db.name
    root.mkdir(parents=True, exist_ok=True)
    key = uuid4().hex
    wav = root/(key+'.wav')
    shutil.copyfile(RUNTIME/'p0-meeting/0-four-speakers-zh.wav', wav)
    with wave.open(str(wav)) as audio:
        length = audio.getnframes()
    turns = [dict(start=0, end=32000, speaker=1, text='呃，API 网关的超时设置为 30 秒。'),
             dict(start=32000, end=64000, speaker=2, text='嗯。')]
    item = dict(id=key, title='本地会后处理', created=1, length=length, finished=True, turns=turns, marks=[])
    (root/(key+'.json')).write_text(json.dumps(item), encoding='utf8')
    p = browser.new_page(locale='zh-CN')
    p.set_default_timeout(20000)
    errors = []
    p.on('pageerror', lambda e: errors.append(str(e)))
    try:
        p.goto(isolated_server['base_url']+'/meetings')
        p.get_by_role('button',name='历史会议',exact=True).click()
        p.get_by_role('button',name=item['title']).first.click()
        for width in (390,800,1024,1280,1440):
            p.set_viewport_size(dict(width=width,height=850))
            if width==390:
                p.get_by_role('button',name='会议操作',exact=True).click()
            expect(p.get_by_role('button', name='高级转写')).to_be_visible()
            assert p.evaluate('document.documentElement.scrollWidth <= innerWidth')
        p.get_by_role('button',name='高级转写').press('Enter')
        text = p.get_by_role('switch',name='使用高级转写稿')
        expect(text).to_be_checked(timeout=190000)
        expect(p.get_by_text('API 网关的超时设置为 30 秒。', exact=True)).to_be_visible()
        expect(p.get_by_text('嗯。', exact=True)).to_be_visible()
        with p.expect_download() as download:
            p.get_by_role('link', name='导出高级转写稿').click()
        assert '呃，' not in download.value.path().read_text()
        text.press('Space')
        expect(p.get_by_text(turns[0]['text'],exact=True)).to_be_visible()
        p.get_by_role('button',name='智能降噪').click()
        audio = p.get_by_role('switch',name='使用降噪录音')
        expect(audio).to_be_checked(timeout=45000)
        assert 'enhanced=true' in p.locator('audio').get_attribute('src')
        with p.expect_download() as download:
            p.get_by_text('下载降噪录音').click()
        with wave.open(str(download.value.path())) as clean:
            assert clean.getnframes() == length
        audio.click()
        assert 'enhanced' not in p.locator('audio').get_attribute('src')
        assert json.loads((root/(key+'.json')).read_text())['turns'] == turns
        assert not errors
    finally:
        p.close()
