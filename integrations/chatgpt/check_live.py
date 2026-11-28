"""Read-only live verification. Credentials are supplied via hidden stdin."""
import base64
import hashlib
import json
from pathlib import Path
import sys
import termios
import time
import uuid

import httpx
from cryptography.hazmat.primitives.serialization import load_der_private_key


def main():
    if sys.stdin.isatty():
        settings=termios.tcgetattr(sys.stdin)
        hidden=settings.copy(); hidden[3]&=~termios.ECHO
        termios.tcsetattr(sys.stdin,termios.TCSANOW,hidden)
        print('Ready for live-check credentials on hidden stdin.',flush=True)
    else:
        settings=None
    try:
        config=json.loads(sys.stdin.readline())
    finally:
        if settings is not None:termios.tcsetattr(sys.stdin,termios.TCSANOW,settings)
    key=load_der_private_key(base64.urlsafe_b64decode(config['signing_key']+'==='),password=None)
    upstream='https://roman21ai-yumikofv.mia0.amvera.tech'
    gateway='https://roman21ai.ioshi9212.chatgpt.site/mcp'
    subject='transport-readonly-check-'+uuid.uuid4().hex
    def signed(path):
        timestamp=str(int(time.time()));nonce=uuid.uuid4().hex
        canonical='\n'.join(['GET',path,timestamp,nonce,subject,hashlib.sha256(b'').hexdigest()])
        sig=base64.urlsafe_b64encode(key.sign(canonical.encode())).decode().rstrip('=')
        return {'x-roman21-subject':subject,'x-roman21-timestamp':timestamp,'x-roman21-nonce':nonce,'x-roman21-signature':sig}
    report={}
    with httpx.Client(timeout=30) as client:
        status=client.get(upstream+'/__roman21__/status');status.raise_for_status()
        report['amvera_transport']=status.json()
        assert status.json()['transport_version']=='1'
        anon=client.get(upstream+'/novels')
        assert anon.status_code==401
        report['anonymous_data_access_http']=anon.status_code
        manifest=client.get(upstream+'/runtime',headers=signed('/runtime'));manifest.raise_for_status()
        packet=manifest.json();parts=[]
        for index in range(packet['chunk_count']):
            path=f'/runtime/{index}'
            chunk=client.get(upstream+path,headers=signed(path));chunk.raise_for_status()
            parts.append(chunk.json()['content'])
            print(f'Runtime chunk {index+1}/{packet["chunk_count"]} verified.',flush=True)
        from app.runtime_access import runtime_payload
        reconstructed=json.loads(''.join(parts))
        assert reconstructed==runtime_payload()
        report['runtime_matches_preserved_engine']=True
        report['runtime_chunks']=len(parts)
        report['runtime_sha256']=hashlib.sha256(''.join(parts).encode()).hexdigest()
        path='/sessions/nonexistent-verification-session/preview'
        denied=client.get(upstream+path,headers=signed(path))
        assert denied.status_code==404
        report['unowned_session_http']=denied.status_code
        platform={'OAI-Sites-Authorization':'Bearer '+config['site_access']}
        mcp_authenticated=False
        for method in ['server/discover','tools/list']:
            response=client.post(gateway,headers=platform,json={'jsonrpc':'2.0','id':1,'method':method,'params':{}})
            if response.status_code==401:
                # Site service access is not a ChatGPT user's MCP OAuth grant.
                # Keep the boundary intact and report the verification limit.
                report['mcp_oauth_required']=True
                report['mcp_service_discovery_http']=401
                break
            response.raise_for_status();rpc=response.json();assert 'result' in rpc,rpc
            mcp_authenticated=True
            if method=='server/discover':
                report['mcp_protocols']=rpc['result']['supportedVersions']
            else:
                names=[x['name'] for x in rpc['result']['tools']]
                assert len(names)==29,names
                report['mcp_tool_count']=len(names);report['mcp_tools']=names
        if mcp_authenticated:
            blocked=client.post(gateway,headers=platform,json={'jsonrpc':'2.0','id':2,'method':'tools/call','params':{'name':'connectionStatus','arguments':{}}})
            blocked.raise_for_status();assert blocked.json()['result']['isError'] is True
            report['service_token_without_user_cannot_call_user_tools']=True
    out=Path(__file__).with_name('LIVE_VERIFICATION.json')
    report['checked_at_utc']=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
    report['chatgpt_native_tool_invocation']='Requires a new chat; tools not loaded in the authoring conversation'
    report['real_ios_android_tested']=False
    out.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(report,ensure_ascii=False,indent=2),flush=True)


if __name__=='__main__':
    main()
