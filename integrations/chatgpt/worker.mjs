// Remote-only, authenticated Sites MCP gateway. No game rules live here.
const UPSTREAM = 'https://roman21ai-yumikofv.mia0.amvera.tech';
const encoder = new TextEncoder();
const json = (body, status=200) => new Response(JSON.stringify(body), {status, headers:{'content-type':'application/json; charset=utf-8','cache-control':'no-store'}});
const b64url = bytes => btoa(String.fromCharCode(...bytes)).replaceAll('+','-').replaceAll('/','_').replaceAll('=','');
const unb64url = text => Uint8Array.from(atob(text.replaceAll('-','+').replaceAll('_','/')), c=>c.charCodeAt(0));
const hex = bytes => [...new Uint8Array(bytes)].map(x=>x.toString(16).padStart(2,'0')).join('');
const digest = async text => hex(await crypto.subtle.digest('SHA-256',encoder.encode(text)));
const result = (value,isError=false,structured=false) => ({content:[{type:'text',text:JSON.stringify(value)}],...(structured&&!isError?{structuredContent:value}:{}),isError});
const statusTool = {name:'connectionStatus',description:'Check the cloud gateway and Amvera transport readiness without creating a novel or turn.',inputSchema:{type:'object',properties:{},additionalProperties:false},annotations:{readOnlyHint:true,destructiveHint:false,openWorldHint:false}};

function rejectUpstreamRedirect(response) {
  if (response.status>=300 && response.status<400) throw new Error(`UPSTREAM_REDIRECT_BLOCKED: HTTP ${response.status}`);
}

async function upstreamStatus() {
  const r = await fetch(UPSTREAM+'/__roman21__/status',{redirect:'manual',signal:AbortSignal.timeout(15000)});
  rejectUpstreamRedirect(r);
  if (!r.ok) return {ready:false,reason:'Amvera has not deployed the signed transport yet',upstream_status:r.status};
  const value = await r.json();
  return {ready:value.transport_version==='1',...value};
}

async function invoke(op,args,subject,env) {
  const schema=op.tool.inputSchema;
  if (!args || Array.isArray(args) || typeof args!=='object') throw new Error('Arguments must be an object');
  for (const key of schema.required) if (!(key in args)) throw new Error('Missing argument: '+key);
  for (const key of Object.keys(args)) if (!(key in schema.properties)) throw new Error('Unknown argument: '+key);
  let path=op.path;
  const query=new URLSearchParams();
  for (const p of op.parameters) {
    if (!(p.name in args)) continue;
    const value=args[p.name];
    if (p.schema.type==='integer' && !Number.isInteger(value)) throw new Error('Expected integer: '+p.name);
    if (p.in==='path') {
      if (typeof value==='string' && (!value || value==='.' || value.includes('..') || /[\\/\x00-\x1f]/.test(value))) throw new Error('Unsafe path identifier');
      path=path.replace('{'+p.name+'}',encodeURIComponent(String(value)));
    } else if (p.in==='query') query.set(p.name,String(value));
  }
  if ([...query].length) path+='?'+query;
  const bodyObject=Object.fromEntries(op.bodyKeys.filter(k=>k in args).map(k=>[k,args[k]]));
  const body=op.bodyKeys.length?JSON.stringify(bodyObject):'';
  if (encoder.encode(body).length>8*1024*1024) throw new Error('Request exceeds transport limit');
  const headers={'content-type':'application/json'};
  const timestamp=String(Math.floor(Date.now()/1000));
  const nonce=crypto.randomUUID();
  const canonical=[op.method,path,timestamp,nonce,subject,await digest(body)].join('\n');
  if (!env.ROMAN21_SIGNING_KEY) throw new Error('Gateway signing key is not configured');
  const key=await crypto.subtle.importKey('pkcs8',unb64url(env.ROMAN21_SIGNING_KEY),{name:'Ed25519'},false,['sign']);
  headers['x-roman21-subject']=subject;
  headers['x-roman21-timestamp']=timestamp;
  headers['x-roman21-nonce']=nonce;
  headers['x-roman21-signature']=b64url(new Uint8Array(await crypto.subtle.sign('Ed25519',key,encoder.encode(canonical))));
  const response=await fetch(UPSTREAM+path,{method:op.method,headers,body:body||undefined,redirect:'manual',signal:AbortSignal.timeout(55000)});
  rejectUpstreamRedirect(response);
  // Refuse an unprotected historical server. A 200 from an old deployment
  // must never silently masquerade as authenticated session isolation.
  if (response.headers.get('x-roman21-transport')!=='1') throw new Error('AMVERA_TRANSPORT_NOT_DEPLOYED: deploy integrations.chatgpt.amvera:app before gameplay');
  const text=await response.text();
  let value;
  try {value=JSON.parse(text);} catch {throw new Error('Invalid upstream JSON response');}
  const chunk=Boolean(op.tool.outputSchema);
  if(response.ok && chunk && (!value || typeof value.content!=='string' || !value.content.length || value.chunk_index!==args.chunk_index || !Number.isInteger(value.chunk_count) || value.chunk_count<=args.chunk_index)) throw new Error('UPSTREAM_CHUNK_INVALID: expected complete nonempty content and matching chunk metadata');
  return result(value,!response.ok,chunk);
}

export default {
  async fetch(request,env) {
    const url=new URL(request.url);
    if (url.pathname==='/') return new Response(`<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Roman2.1AI</title><style>body{background:#15121b;color:#eee7df;font:18px/1.6 system-ui;max-width:760px;margin:12vh auto;padding:24px}h1{font-size:44px}code{color:#d1a8ff}a{color:#d1a8ff}</style><h1>Roman2.1AI</h1><p>Приватное облачное подключение к историческому движку Roman2.1AI на Amvera.</p><p>Откройте плагин в ChatGPT и начните новый чат. Сохранённая сессия продолжается по её точному ID.</p><p>MCP: <code>/mcp</code>. Локальный компьютер не требуется.</p><p>Механика и runtime хранятся в оригинальном сервере. При отсутствии защищённого транспорта на Amvera игровые вызовы блокируются.</p></html>`,{headers:{'content-type':'text/html; charset=utf-8','cache-control':'no-store'}});
    if (url.pathname!=='/mcp') return json({error:'not_found'},404);
    if (request.method!=='POST') return json({error:'method_not_allowed'},405);
    let rpc;
    try {rpc=await request.json();} catch {return json({jsonrpc:'2.0',id:null,error:{code:-32700,message:'Parse error'}},400);}
    if (!rpc || rpc.jsonrpc!=='2.0' || typeof rpc.method!=='string') return json({jsonrpc:'2.0',id:rpc?.id??null,error:{code:-32600,message:'Invalid Request'}},400);
    const reply = value => json({jsonrpc:'2.0',id:rpc.id??null,result:value});
    if (rpc.method==='server/discover') return reply({supportedVersions:['2026-07-28'],capabilities:{tools:{}}});
    if (rpc.method==='initialize') return reply({protocolVersion:'2025-03-26',capabilities:{tools:{}},serverInfo:{name:'Roman2.1AI',version:'1.0.0'}});
    if (rpc.method==='notifications/initialized' || rpc.method==='notifications/cancelled') return new Response(null,{status:202});
    if (rpc.method==='ping') return reply({});
    if (rpc.method==='tools/list') return reply({tools:[statusTool,...OPERATIONS.map(o=>o.tool)]});
    if (rpc.method!=='tools/call') return json({jsonrpc:'2.0',id:rpc.id??null,error:{code:-32601,message:'Method not found'}});
    const subject=request.headers.get('oai-authenticated-user-id');
    if (!subject || /[\r\n]/.test(subject)) return reply(result({error:'Authenticated ChatGPT user is required'},true));
    try {
      if (rpc.params?.name==='connectionStatus') return reply(result({gateway:'Roman2.1AI',remote:true,subject,upstream:await upstreamStatus()}));
      const op=OPERATIONS.find(o=>o.name===rpc.params?.name);
      if (!op) return reply(result({error:'Unknown tool'},true));
      // Check BEFORE forwarding: an old public API must not receive writes.
      const status=await upstreamStatus();
      if (!status.ready) return reply(result({error:'AMVERA_TRANSPORT_NOT_DEPLOYED',...status},true));
      return reply(await invoke(op,rpc.params.arguments??{},subject,env));
    } catch (error) {
      return reply(result({error:String(error.message||error)},true));
    }
  }
};
