import io
import wave
from uuid import uuid4

import pytest

from app.modules.meetings import service

API = '/api/v2/meetings'


def test_missing_models_and_no_session(client, csrf_headers, monkeypatch, tmp_path):
    monkeypatch.setattr(service, 'MODELS', tmp_path)
    headers = {**csrf_headers, 'X-Meeting-Session': str(uuid4())}
    assert client.post(API+'/session/open', headers=headers).status_code == 503
    assert client.post(API+'/start', headers=headers, json={'title': '会议'}).status_code == 409
    assert client.post(API+'/start', json={}).status_code == 403
    assert client.get(API).json() == []


@pytest.mark.skipif(not (service.MODELS/'speaker.onnx').exists(), reason='requires local P0 models')
def test_live_recording(client, csrf_headers, app):
    headers = {**csrf_headers, 'X-Meeting-Session': str(uuid4())}

    def send(path, **kwargs):
        return client.post(API+path, headers=headers, **kwargs)

    assert send('/session/open').is_success
    proc = app.state.meetings.worker
    assert client.post(API+'/session/open', headers={**headers,'X-Meeting-Session':str(uuid4())}).status_code == 409
    key = send('/start', json={'title':'测试'}).json()['id']
    url = f'/{key}/audio?offset='
    assert send(url+'0', content=b'a').status_code == 422
    assert send(url+'0', content=bytes(32002)).status_code == 422
    assert send(url+'2', content=bytes(10)).status_code == 409
    assert send(url+'0', content=bytes(12800)).json()['end'] == 6400
    marks = f'/{key}/marks'
    assert send(marks, json={'start':0,'end':6401}).status_code == 422
    mark = send(marks, json={'start':0,'end':6400}).json()[0]
    mark['comment'] = '需要跟进'
    assert send(marks, json=mark).json() == [mark]
    assert send(url+'6400&finish=true').is_success
    assert send('/session/close').is_success
    assert proc.returncode is not None
    assert client.get(API+'/'+key).json()['marks'] == [mark]
    with wave.open(io.BytesIO(client.get(API+'/'+key+'/audio').content)) as wav:
        assert wav.getnframes() == 6400 and wav.getframerate() == 16000


@pytest.mark.skipif(not (service.MODELS/'speaker.onnx').exists() or
                    not (service.RUNTIME_DIR/'p0-meeting/0-four-speakers-zh.wav').exists(),
                    reason='requires local P0 models and public sample')
def test_full_four_voice_sample_and_interruption(client, csrf_headers, app):
    headers = {**csrf_headers, 'X-Meeting-Session': str(uuid4())}

    def send(path, **kwargs):
        r = client.post(API+path, headers=headers, **kwargs)
        assert r.is_success, r.text
        return r.json()

    send('/session/open')
    key = send('/start', json={'title': '四人样本'})['id']
    total = 0
    with wave.open(str(service.RUNTIME_DIR/'p0-meeting/0-four-speakers-zh.wav')) as f:
        while block := f.readframes(6400):
            turn = send(f'/{key}/audio?offset={total}', content=block)
            total += len(block)//2
            assert turn['end'] == total
    send(f'/{key}/audio?offset={total}&finish=true')
    result = client.get(API+'/'+key).json()
    print('voice groups',[(t['start']/16000, t['end']/16000, t['speaker']) for t in result['turns']])
    assert len({t['speaker'] for t in result['turns']} - {0}) >= 2
    assert client.post(API+f'/{key}/speaker', headers=headers, json={'start':0,'speaker':888}).status_code == 422
    assert send(f'/{key}/speaker', json={'start':0,'speaker':2})['speaker'] == 2
    assert result['length'] == total
    import time
    job = send(f'/{key}/review', json={})['id']
    for _ in range(120):
        status = send(f'/{key}/review/{job}/poll', json={})
        if status['changes'] is not None:
            break
        time.sleep(0.3)
    assert status['progress'] == 100
    print('offline suggestions', status['changes'])
    assert all(row['start'] != 0 for row in status['changes'])
    assert client.post(API+f'/{key}/review/{job}/apply', headers=headers, json={'starts':[0]}).status_code == 422
    send(f'/{key}/review/{job}/cancel', json={})
    other = send('/start' , json={'title': '断开测试'})['id']
    send(f'/{other}/audio?offset=0', content=bytes(2000))
    send('/session/close')
    interrupted = client.get(API+'/'+other).json()
    assert not interrupted['finished'] and interrupted['length'] == 1000
    assert app.state.meetings.worker is None


def test_review_protects_manual_and_ambiguous_turns():
    from app.modules.meetings.review import proposals
    turns = [dict(start=i*16000, end=(i+1)*16000, speaker=s) for i,s in enumerate([1, 0, 2, 1])]
    turns[2]['manual'] = True
    segments = [(0, 48000, 99), (48000, 56000, 3), (56000, 64000, 99)]
    assert proposals(dict(turns=turns), segments) == [
        dict(start=16000, speaker=1), dict(start=48000, speaker=None)]


def test_people_and_transcript(client, csrf_headers, db_path):
    key = uuid4().hex
    root = db_path.parent.parent / 'meetings' / db_path.name
    root.mkdir(parents=True)
    turns = [dict(start=i*16000, end=(i+1)*16000, text=t, speaker=i+1)
             for i,t in enumerate(['第一段', '第二段'])]
    marks = [dict(start=8000,end=24000,comment='复核\n排期'), dict(start=24000,end=30000,comment=''),
             dict(start=34000,end=36000,comment='无字幕也保留')]
    service.save(root,dict(id=key,title='测试会议',created=0,turns=turns,marks=marks,finished=False))
    url = API+'/'+key
    def link(number, **body):
        return client.post(url+f'/people/{number}',headers=csrf_headers,json=body)
    assert link(0, name='未知').status_code == 422
    assert link(1, stakeholder_id=123456).status_code == 422
    assert link(1, note='x'*1001).status_code == 422
    created = client.post('/api/v2/stakeholders', headers={**csrf_headers,'Idempotency-Key':str(uuid4())},
                          json=dict(name='小林',role='产品',email='test@example.com')).json()['data']
    assert link(1, stakeholder_id=created['id'],org='研发部').json()['name'] == '小林'
    assert link(2, name='小王',role='开发').is_success
    response = client.get(url+'/transcript')
    assert response.headers['content-disposition'].startswith('attachment;')
    text = response.text
    assert text.index('第一段') < text.index('第二段')
    assert all(x in text for x in ['小林', '小王', '研发部', '产品', '录制中断', '无评论', '无字幕也保留'])
    assert text.count('复核') == 1 and text.count('〔标记 1〕') == 2
    assert 'test@example.com' not in text
    assert link(1, name='本场别名').json()['stakeholder_id'] is None
    assert client.get(url).json()['marks'] == marks


def test_material_excludes_private_notes_and_guards_empty(client, db_path):
    key = uuid4().hex
    root = db_path.parent.parent / 'meetings' / db_path.name
    root.mkdir(parents=True, exist_ok=True)
    item = dict(id=key, title='研发例会', created=0, finished=True, turns=[], marks=[
        dict(start=0, end=8000, comment='私密评论')], people={
            '1': dict(name='小陈', stakeholder_id=431, org='私密部门', note='私密备注')
        }, insights={'summary':'私密推断'})
    url = API + '/' + key + '/material'
    service.save(root, item)
    assert client.get(url).status_code == 422
    item['turns'] = [dict(start=0, end=16000, speaker=1, text='本周交付。'),
                     dict(start=16000, end=32000, speaker=0, text='待复核。')]
    service.save(root, item)
    data = client.get(url).json()
    assert '研发例会' in data['filename']
    assert '小陈（说话人 1）：本周交付。' in data['text']
    assert '说话人待确认：待复核。' in data['text']
    assert '00:00:01.000' in data['text']
    assert '私密' not in str(data) and '431' not in data['text']


@pytest.mark.skipif(not (service.MODELS/'speaker.onnx').exists() or
                    not (service.RUNTIME_DIR/'p0-meeting/0-four-speakers-zh.wav').exists(),
                    reason='requires local models and public audio')
def test_recover_tail_after_worker_exit(client, app, csrf_headers):
    import os
    import signal
    import time

    headers = {**csrf_headers, 'X-Meeting-Session':str(uuid4())}

    def post(path, **kwargs):
        return client.post(API+path, headers=headers, **kwargs)

    assert post('/session/open').is_success
    key = post('/start', json={'title':'中断恢复'}).json()['id']
    path = '/'+key
    assert client.get(API+path+'/material').status_code == 409
    with wave.open(str(service.RUNTIME_DIR/'p0-meeting/0-four-speakers-zh.wav')) as sound:
        for i in range(18):
            assert post(path+'/audio?offset='+str(i*6400), content=sound.readframes(6400)).is_success
    before = client.get(API+path).json()
    assert before['turns'] and before['recognized'] < before['length']
    marks = post(path+'/marks',json={'start':0,'end':60000,'comment':'测试保留'}).json()
    proc = app.state.meetings.worker
    os.kill(proc.pid, signal.SIGKILL)
    for _ in range(100):
        if proc.returncode is not None:
            break
        time.sleep(.02)
    assert post('/session/ping').status_code == 409
    assert post('/session/open').is_success
    recovered = post(path+'/recover').json()
    assert recovered['recognized'] == recovered['length'] == before['length']
    assert recovered['marks'] == marks and not recovered['finished']
    assert recovered['turns'][:len(before['turns'])] == before['turns']
    assert len(recovered['turns']) > len(before['turns'])
    assert recovered['turns'][-1]['speaker'] == 0
    assert recovered['turns'][-1]['start'] >= before['recognized']
    assert post(path+'/recover').json() == recovered
    assert '录制中断' in client.get(API+path+'/material').json()['text']
    worker = app.state.meetings.worker
    app.state.meetings.deadline = 0
    assert post('/session/open').is_success
    assert worker.returncode is not None
    assert post('/session/close').is_success
    assert app.state.meetings.worker is None and app.state.meetings.timer is None
