import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const source=fs.readFileSync(new URL('../../dist/server/index.js',import.meta.url),'utf8');
const worker=(await import('data:text/javascript;base64,'+Buffer.from(source).toString('base64'))).default;
const key=await crypto.subtle.generateKey({name:'Ed25519'},true,['sign','verify']);
const env={ROMAN21_SIGNING_KEY:Buffer.from(await crypto.subtle.exportKey('pkcs8',key.privateKey)).toString('base64url')};
const rpc=(method,params={},subject='alice')=>new Request('https://test.local/mcp',{method:'POST',headers:{'content-type':'application/json',...(subject?{'oai-authenticated-user-id':subject}:{})},body:JSON.stringify({jsonrpc:'2.0',id:1,method,params})});
const status=()=>new Response(JSON.stringify({transport_version:'1',ownership:'enforced'}),{headers:{'content-type':'application/json'}});

test('discovery exposes historical Action surface and no oversized/batch reads',async()=>{
  const r=await (await worker.fetch(rpc('tools/list'),env)).json();
  assert.equal(r.result.tools.length,29);
  const names=r.result.tools.map(t=>t.name);
  assert(names.includes('commitAudit')&&names.includes('rollbackLastTurn')&&names.includes('recoverSessionCurrent'));
  for(const name of ['getTurnPacketChunkBatch','getAuditSnapshotChunkBatch','getCharacterMemory','getCharacterBundle','getSession','saveNovelRaw']) assert(!names.includes(name));
  const discover=await(await worker.fetch(rpc('server/discover'),env)).json();
  assert.deepEqual(discover.result.supportedVersions,['2026-07-28']);
});

test('missing identity fails before any upstream access',async()=>{
  globalThis.fetch=()=>{throw new Error('unexpected upstream request');};
  const r=await(await worker.fetch(rpc('tools/call',{name:'createNovelDraft',arguments:{novel_id:'x',title:'X'}},null),env)).json();
  assert.equal(r.result.isError,true);
});

test('unprotected Amvera deployment blocks writes before forwarding',async()=>{
  let calls=0;
  globalThis.fetch=async url=>{calls++;assert(url.endsWith('/__roman21__/status'));return new Response('{}',{status:404});};
  const r=await(await worker.fetch(rpc('tools/call',{name:'createNovelDraft',arguments:{novel_id:'x',title:'X'}}),env)).json();
  assert.equal(calls,1);assert.equal(r.result.isError,true);
});

test('raw input and signed identity survive gateway byte-for-byte',async()=>{
  const raw='  (шаг) Привет, блин!\nТочно так.  ';
  let calls=0;
  globalThis.fetch=async(url,options)=>{
    calls++;
    if(url.endsWith('/__roman21__/status')) return status();
    assert.equal(url,'https://roman21ai-yumikofv.mia0.amvera.tech/sessions/abc/turn-packet');
    assert.equal(JSON.parse(options.body).user_input,raw);
    const h=options.headers;
    assert.equal(h['x-roman21-subject'],'alice');
    const digest=Buffer.from(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(options.body))).toString('hex');
    const canonical=['POST','/sessions/abc/turn-packet',h['x-roman21-timestamp'],h['x-roman21-nonce'],'alice',digest].join('\n');
    assert(await crypto.subtle.verify('Ed25519',key.publicKey,Buffer.from(h['x-roman21-signature'],'base64url'),new TextEncoder().encode(canonical)));
    return new Response('{"packet_id":"original","chunk_count":4}',{headers:{'x-roman21-transport':'1'}});
  };
  const r=await(await worker.fetch(rpc('tools/call',{name:'prepareTurn',arguments:{session_id:'abc',user_input:raw}}),env)).json();
  assert.equal(calls,2);assert.equal(r.result.isError,false);assert.equal(JSON.parse(r.result.content[0].text).packet_id,'original');
});

test('path traversal and forged identity arguments are rejected',async()=>{
  let forwarded=0;
  globalThis.fetch=async url=>{assert(url.endsWith('/__roman21__/status'));forwarded++;return status();};
  for(const args of [{session_id:'../other',user_input:'x'},{session_id:'abc',user_input:'x',subject:'bob'}]){
    const r=await(await worker.fetch(rpc('tools/call',{name:'prepareTurn',arguments:args}),env)).json();
    assert.equal(r.result.isError,true);
  }
  assert.equal(forwarded,2);
});
