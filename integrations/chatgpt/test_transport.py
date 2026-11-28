"""Boundary tests with temporary data; never touches live novel sessions."""
import base64
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import uuid

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient

TEST_KEY = Ed25519PrivateKey.generate()
os.environ['ROMAN21_PUBLIC_KEY'] = base64.urlsafe_b64encode(TEST_KEY.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)).decode().rstrip('=')
from integrations.chatgpt import amvera
from app import storage


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(amvera, 'KEY', TEST_KEY.public_key())
    monkeypatch.setattr(storage, 'DATA_DIR', tmp_path)
    monkeypatch.setattr(storage, 'LIBRARY_DIR', tmp_path / 'library')
    monkeypatch.setattr(storage, 'SESSIONS_DIR', tmp_path / 'sessions')
    with TestClient(amvera.app) as c:
        yield c


def headers(method, path, body=b'', subject='alice', timestamp=None, nonce=None):
    timestamp = str(timestamp if timestamp is not None else int(time.time()))
    nonce = nonce or uuid.uuid4().hex
    message = '\n'.join([method,path,timestamp,nonce,subject,hashlib.sha256(body).hexdigest()])
    sig = base64.urlsafe_b64encode(TEST_KEY.sign(message.encode())).decode().rstrip('=')
    return {'x-roman21-subject':subject,'x-roman21-timestamp':timestamp,'x-roman21-nonce':nonce,'x-roman21-signature':sig,'content-type':'application/json'}


def call(c, method, path, value=None, subject='alice'):
    body = json.dumps(value,ensure_ascii=False,separators=(',',':')).encode() if value is not None else b''
    return c.request(method,path,content=body,headers=headers(method,path,body,subject))


def template(novel_id='boundary_test'):
    return {'novel_id':novel_id,'title':'Transport test','novel':{'pov_character':'pov'},'characters':[{'character_id':'pov','name':'POV','is_pov':True}], 'lore':{},'starting_state':{'pov':{'character_id':'pov'},'current':{'date':'01.09.2026','time':'10:00','location':'room','present_characters':['pov']}}}


def session(c):
    r = call(c,'POST','/novels/raw',{'template_json':json.dumps(template())})
    assert r.status_code == 200, r.text
    r = call(c,'POST','/sessions',{'novel_id':'boundary_test'})
    assert r.status_code == 200, r.text
    return r.json()['session_id']


def test_anonymous_spoofed_tampered_expired_and_replayed_requests(client):
    assert client.get('/health').status_code == 200
    assert client.get('/novels').status_code == 401
    assert client.get('/novels',headers={'oai-authenticated-user-id':'alice'}).status_code == 401
    assert client.get('/novels',headers=headers('GET','/runtime')).status_code == 401
    assert client.get('/novels',headers=headers('GET','/novels',timestamp=int(time.time())-120)).status_code == 401
    h = headers('GET','/novels')
    assert client.get('/novels',headers=h).status_code == 200
    assert client.get('/novels',headers=h).status_code == 401
    body=b'{"novel_id":"evil","title":"bad"}'
    assert client.post('/novel-drafts',content=body,headers=headers('POST','/novel-drafts',b'{}')).status_code == 401


def test_cross_user_access_and_legacy_claim_denied(client):
    sid = session(client)
    assert call(client,'GET',f'/sessions/{sid}/preview').status_code == 200
    for path in [f'/sessions/{sid}',f'/sessions/{sid}/preview',f'/sessions/{sid}/context-stats',f'/sessions/{sid}/turns?start_turn=1&end_turn=1']:
        assert call(client,'GET',path,subject='bob').status_code == 404
    assert call(client,'POST',f'/sessions/{sid}/resume',subject='bob').status_code == 404
    assert call(client,'POST',f'/sessions/{sid}/rollback-last-turn',{'expected_turn_number':1,'confirm':True},subject='bob').status_code == 404
    assert call(client,'GET','/novels',subject='bob').json() == {'novels':[]}
    assert call(client,'POST','/novel-drafts',{'novel_id':'boundary_test','title':'collision'},subject='bob').status_code == 404
    legacy = storage.create_session(template('legacy'))['session_id']
    assert call(client,'POST',f'/sessions/{legacy}/resume').status_code == 404
    storage.save_novel(template('old_unowned'))
    assert call(client,'POST','/novel-drafts',{'novel_id':'old_unowned','title':'claim'}).status_code == 404


def test_full_draft_chunk_protocol_and_cross_user_reads(client):
    draft = call(client,'POST','/novel-drafts',{'novel_id':'draft_test','title':'Draft'}).json()['draft_id']
    for name,value in template('draft_test').items():
        if name in {'novel_id','title','version'}: continue
        r=call(client,'POST',f'/novel-drafts/{draft}/sections',{'section_name':name,'section_json':json.dumps(value)})
        assert r.status_code == 200, r.text
    assert call(client,'GET',f'/novel-drafts/{draft}',subject='bob').status_code == 404
    assert call(client,'POST',f'/novel-drafts/{draft}/finalize').status_code == 200
    read=call(client,'POST',f'/novel-drafts/{draft}/read').json()
    path=f"/novel-reads/{read['read_id']}/0"
    assert call(client,'GET',path,subject='bob').status_code == 404
    reconstructed=''
    for i in range(read['chunk_count']):
        reconstructed+=call(client,'GET',f"/novel-reads/{read['read_id']}/{i}").json()['content']
    assert json.loads(reconstructed)['novel_id']=='draft_test'
    sid=call(client,'POST',f'/novel-drafts/{draft}/session').json()['session_id']
    assert call(client,'GET',f'/sessions/{sid}/preview').status_code == 200


def test_turn_bytes_retry_audit_and_rollback_preserved(client):
    sid=session(client)
    raw='  (идёт) Привет, блин!\nБез замены слов.  '
    packet=call(client,'POST',f'/sessions/{sid}/turn-packet',{'user_input':raw}).json()
    again=call(client,'POST',f'/sessions/{sid}/turn-packet',{'user_input':raw}).json()
    assert again['packet_id']==packet['packet_id']
    payload={'user_input':raw,'scene_output':'🎭 Transport test · осень\n🕒 День 1 · вторник, 01.09.2026, 10:00 · 📍 room\n\nСцена 1.\n\nСостояние: нормально\nОтношения:\n\nХод 1 · цикл 1/15','extracted':{'persistence_reviewed':True,'chronology':[],'knowledge_add':[],'experiences_add':[],'dialogue_memory_add':[]}}
    assert call(client,'POST',f'/sessions/{sid}/turns',payload).status_code==409
    complete=''
    for i in range(packet['chunk_count']):
        complete+=call(client,'GET',f"/sessions/{sid}/turn-packet/{packet['packet_id']}/{i}").json()['content']
    assert json.loads(complete)
    result=call(client,'POST',f'/sessions/{sid}/turns',payload)
    assert result.status_code==200, result.text
    assert result.json()['turn_number']==1
    # Preserve the historical engine's duplicate-commit refusal; transport
    # must not manufacture idempotency or create another gameplay turn.
    duplicate=call(client,'POST',f'/sessions/{sid}/turns',payload)
    assert duplicate.status_code==409, duplicate.text
    saved=storage._read_turns(storage.SESSIONS_DIR/sid)
    assert len(saved)==1 and saved[0]['user_input']==raw
    assert call(client,'POST',f'/sessions/{sid}/rollback-last-turn',{'expected_turn_number':2,'confirm':True}).status_code==409
    rolled=call(client,'POST',f'/sessions/{sid}/rollback-last-turn',{'expected_turn_number':1,'confirm':True})
    assert rolled.status_code==200,rolled.text
    assert rolled.json()['turn_number']==0


def test_runtime_response_remains_identical(client):
    from app.runtime_access import runtime_chunk
    r=call(client,'GET','/runtime/0')
    assert r.status_code==200
    assert r.json()==runtime_chunk(0)
    assert r.headers['x-roman21-transport']=='1'
