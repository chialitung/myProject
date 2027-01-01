"""Post-meeting processing uses independent copies and never sends audio to Ollama."""
import time
from uuid import uuid4

import pytest

from app.api import meetings
from app.errors import AppError
from app.modules.meetings import enhancement, service


@pytest.fixture
def sample(db_path):
    root = db_path.parent.parent / 'meetings' / db_path.name
    root.mkdir(parents=True)
    key = uuid4().hex
    item = dict(id=key, title='项目评审', created=1, finished=True, marks=[],
                turns=[dict(start=0, end=12000, text='呃，API 3.1 啊不能回退，嗯，周五交付。', speaker=1),
                       dict(start=12000, end=16001, text='嗯。', speaker=2)])
    service.save(root, item)
    service.append_audio(root / (key+'.wav'), 0, b'\x10\x01' * 16001)
    return root, item, '/api/v2/meetings/'+key


def wait(client, path):
    for _ in range(200):
        result = client.get(path+'/enhancement').json()
        if result['state'] != 'running':
            return result
        time.sleep(.05)
    pytest.fail('processing timeout')


def test_cleanup(client, csrf_headers, sample, monkeypatch):
    root, item, path = sample
    assert client.get(path+'/transcript?enhanced=true').status_code == 409
    assert client.post(path+'/enhancement/unknown', headers=csrf_headers).status_code == 422
    assert client.post(path+'/enhancement/text').status_code == 403
    item['finished'] = False
    service.save(root, item)
    for kind in ('audio','text'):
        assert client.post(path+'/enhancement/'+kind, headers=csrf_headers).status_code == 409
    item['finished'] = True
    service.save(root, item)
    monkeypatch.setattr(meetings, 'local_cleanup', lambda *_: {'1': '改成下周'})
    assert client.post(path+'/enhancement/text', headers=csrf_headers).is_success
    assert wait(client, path)['state'] == 'failed'
    assert 'clean_text' not in service.load(root, item['id'])
    monkeypatch.setattr(meetings, 'local_cleanup', lambda *_: {'1': True, '2': True, '3': True})
    assert client.post(path+'/enhancement/text', headers=csrf_headers).is_success
    status = wait(client, path)
    assert status['edits'] == {'0': 'API 3.1 不能回退，周五交付。'}
    assert status['audio'] is False
    assert service.load(root, item['id'])['turns'] == item['turns']
    assert '呃，API' in client.get(path+'/transcript').text
    assert '呃，API' in client.get(path+'/material').json()['text']
    cleaned = client.get(path+'/transcript?enhanced=true').text
    assert '呃，API' not in cleaned and '不能回退，周五交付。' in cleaned and '嗯。' in cleaned


def test_candidates():
    for text in ('嗯？','啊！','嗯。','呃逆的定义是“呃”','嗯哼','版本 3.1 不能回退','输出「啊」'):
        assert not enhancement.candidates(text)
    batch = next(enhancement.batches([{'start': 0, 'text': '嗯，我们呃明天确认'}]))
    assert enhancement.clean_batch(batch, lambda *_: {'1':False, '2':True}) == {'0':'嗯，我们明天确认'}
    for invalid in (None, {}, {'1':True}, {'1':True,'2':1}, {'1':True,'2':True,'3':False}):
        with pytest.raises(AppError):
            enhancement.clean_batch(batch, lambda *_: invalid)


@pytest.mark.skipif(not (service.MODELS/'gtcrn_simple.onnx').exists(), reason='requires GTCRN')
def test_audio(client, csrf_headers, sample, monkeypatch, tmp_path):
    root, item, path = sample
    original = client.get(path+'/audio').content
    assert client.get(path+'/audio?enhanced=true').status_code == 404
    with monkeypatch.context() as patch:
        patch.setattr(service, 'MODELS', tmp_path)
        assert client.post(path+'/enhancement/audio', headers=csrf_headers).is_success
        assert wait(client,path)['state'] == 'failed'
        assert not list(root.glob('*.partial'))
    assert client.post(path+'/enhancement/audio', headers=csrf_headers).is_success
    assert wait(client,path)['audio']
    clean = client.get(path+'/audio?enhanced=true&download=true')
    assert clean.is_success and len(clean.content)==len(original) and clean.content!=original
    assert client.get(path+'/audio').content == original
    assert client.get(path).json()['turns'] == item['turns']
    assert client.post(path+'/remove', headers=csrf_headers, json=dict(scope='audio',revision=0)).is_success
    assert not list(root.glob('*.wav'))
    assert client.post(path+'/enhancement/audio', headers=csrf_headers).status_code == 409
