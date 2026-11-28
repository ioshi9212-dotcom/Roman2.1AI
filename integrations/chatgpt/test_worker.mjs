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

// The deployed edge runtime accepts only follow/manual. Native Node fetch
// also accepts error, so the regression tests must enforce the real host rule.
const edgeFetch = handler => async (url,options={}) => {
  if (!['follow','manual'].includes(options.redirect)) throw new Error('Invalid redirect value');
  assert.equal(options.redirect,'manual','Signed upstream requests must never follow redirects');
  return handler(url,options);
};

test('connectionStatus and health work with the edge redirect policy',async()=>{
  let calls=0;
  globalThis.fetch=edgeFetch(async(url,options)=>{
    calls++;
    if(url.endsWith('/__roman21__/status')) return status();
    assert.equal(url,'https://roman21ai-yumikofv.mia0.amvera.tech/health');
    assert.equal(options.method,'GET');
    assert(options.headers['x-roman21-signature']);
    return new Response('{"ok":true}',{headers:{'x-roman21-transport':'1'}});
  });
  for(const name of ['connectionStatus','health']){
    const r=await(await worker.fetch(rpc('tools/call',{name,arguments:{}}),env)).json();
    assert.equal(r.result.isError,false,JSON.stringify(r));
    const value=JSON.parse(r.result.content[0].text);
    if(name==='connectionStatus') assert.equal(value.upstream.ready,true);
    else assert.deepEqual(value,{ok:true});
  }
  assert.equal(calls,3);
});

test('status redirects are reported and block forwarding to the engine',async()=>{
  for(const code of [301,302,303,307,308]){
    let calls=0;
    globalThis.fetch=edgeFetch(async url=>{
      calls++;
      assert(url.endsWith('/__roman21__/status'));
      return new Response(null,{status:code,headers:{location:'https://unexpected.example/status'}});
    });
    for(const name of ['connectionStatus','health']){
      const r=await(await worker.fetch(rpc('tools/call',{name,arguments:{}}),env)).json();
      assert.equal(r.result.isError,true);
      assert.equal(JSON.parse(r.result.content[0].text).error,`UPSTREAM_REDIRECT_BLOCKED: HTTP ${code}`);
    }
    assert.equal(calls,2,'Only the status probes may be sent');
  }
});

test('signed GET and POST redirects never forward headers or bodies to a redirect target',async()=>{
  for(const code of [301,302,303,307,308]){
    for(const [name,args,method] of [
      ['health',{},'GET'],
      ['createNovelDraft',{novel_id:'redirect_probe',title:'Mock-only test'},'POST'],
    ]){
      let calls=0;
      globalThis.fetch=edgeFetch(async(url,options)=>{
        calls++;
        assert(url.startsWith('https://roman21ai-yumikofv.mia0.amvera.tech/'));
        if(url.endsWith('/__roman21__/status')) return status();
        assert.equal(options.method,method);
        assert(options.headers['x-roman21-signature']);
        return new Response(null,{status:code,headers:{location:'https://unexpected.example/collect'}});
      });
      const r=await(await worker.fetch(rpc('tools/call',{name,arguments:args}),env)).json();
      assert.equal(r.result.isError,true);
      assert.equal(JSON.parse(r.result.content[0].text).error,`UPSTREAM_REDIRECT_BLOCKED: HTTP ${code}`);
      assert.equal(calls,2,'One status probe and one original engine request only');
    }
  }
});

const chunkCases=[
 ['getRuntimeChunk',{chunk_index:0}],
 ['getNovelReadChunk',{read_id:'read',chunk_index:0}],
 ['getTurnPacketChunk',{session_id:'s',packet_id:'p',chunk_index:0}],
 ['getCharacterBundleChunk',{session_id:'s',character_id:'c',read_id:'r',chunk_index:0}],
 ['getAuditSnapshotChunk',{session_id:'s',audit_id:'a',chunk_index:0}],
];
test('all five chunk tools declare content in their output schema',async()=>{
 const response=await(await worker.fetch(rpc('tools/list'),env)).json();
 for(const [name] of chunkCases){
  const schema=response.result.tools.find(t=>t.name===name).outputSchema;
  assert.equal(schema.properties.content.type,'string');
  assert(schema.required.includes('content'));
  assert.equal(schema.additionalProperties,true);
 }
});
test('large original chunk is identical in structuredContent and TextContent for all five readers',async()=>{
 const original={content:'{"partial":"Русский текст 😀\\n'.repeat(800),chunk_index:0,chunk_count:6,all_chunks_read:false,extra_original_field:'retained'};
 for(const [name,args] of chunkCases){
  globalThis.fetch=edgeFetch(async url=>url.endsWith('/__roman21__/status')?status():new Response(JSON.stringify(original),{headers:{'x-roman21-transport':'1'}}));
  const response=await(await worker.fetch(rpc('tools/call',{name,arguments:args}),env)).json();
  assert.equal(response.result.isError,false);
  assert.deepEqual(response.result.structuredContent,original);
  assert.deepEqual(JSON.parse(response.result.content[0].text),original);
 }
});
test('empty or mismatched successful chunks fail explicitly; upstream errors stay errors',async()=>{
 for(const [name,args] of chunkCases){
  for(const bad of [{},{content:'',chunk_index:0,chunk_count:6},{content:'x',chunk_index:1,chunk_count:6}]){
   globalThis.fetch=edgeFetch(async url=>url.endsWith('/__roman21__/status')?status():new Response(JSON.stringify(bad),{headers:{'x-roman21-transport':'1'}}));
   const response=await(await worker.fetch(rpc('tools/call',{name,arguments:args}),env)).json();
   assert.equal(response.result.isError,true);
   assert.match(response.result.content[0].text,/UPSTREAM_CHUNK_INVALID/);
   assert.equal(response.result.structuredContent,undefined);
  }
 }
 globalThis.fetch=edgeFetch(async url=>url.endsWith('/__roman21__/status')?status():new Response('{"detail":"Runtime chunk index out of range"}',{status:404,headers:{'x-roman21-transport':'1'}}));
 const response=await(await worker.fetch(rpc('tools/call',{name:'getRuntimeChunk',arguments:{chunk_index:6}}),env)).json();
 assert.equal(response.result.isError,true);
 assert.equal(JSON.parse(response.result.content[0].text).detail,'Runtime chunk index out of range');
});
