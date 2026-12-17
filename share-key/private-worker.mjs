const enc=new TextEncoder();
const cookieName='__Host-workspace_v2',accountPeriod=4*60*60;
const dashboardHTML=/* BUNDLE_DASHBOARD */"";
const b64=arr=>btoa(String.fromCharCode(...arr)).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/,'');
const bytes=s=>Uint8Array.from(atob(s.replace(/-/g,'+').replace(/_/g,'/')),c=>c.charCodeAt(0));
const expires=()=>Math.floor(Date.now()/1000);
const strike='INSERT INTO auth_limits (bucket, slot, hits) VALUES (?1, ?2, 1) ON CONFLICT(bucket) DO UPDATE SET slot=excluded.slot, hits=CASE WHEN auth_limits.slot=excluded.slot THEN auth_limits.hits+1 ELSE 1 END WHERE auth_limits.slot<>excluded.slot OR auth_limits.hits<?3 RETURNING hits';
async function limiter(db,key,scope,value,limit){
 const opaque=b64(new Uint8Array(await crypto.subtle.sign('HMAC',key,enc.encode('rate|'+scope+'|'+value))));
 const r=await db.prepare(strike).bind(opaque,Math.floor(Date.now()/60000),limit).first();
 return Number.isSafeInteger(r?.hits)&&r.hits>=1&&r.hits<=limit;
}
function reply(body,status=200,type='text/plain; charset=utf-8',more={}){
 return new Response(body,{status,headers:{'Content-Type':type,'Cache-Control':'private, no-store, max-age=0','X-Content-Type-Options':'nosniff','X-Robots-Tag':'noindex, nofollow','Referrer-Policy':'same-origin','X-Frame-Options':'DENY',...more}});
}
function gate(error='',status=200,more={}){
 const input=' minlength="22" maxlength="22" pattern="[A-Za-z0-9_\\-]{22}"';
 const prompt='Enter your username and password.';
 const label='Password';
 const body=`<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><meta name="color-scheme" content="dark"><title>Project Workspace | Sign in</title><style>
 :root{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color:#eef5fc;background:#0a1019;line-height:1.5;color-scheme:dark}*{box-sizing:border-box}body{margin:0;min-height:100svh;display:grid;place-items:center;padding:24px;background:radial-gradient(ellipse at 50% 0%,#172d3e 0%,#0a1019 55%)}main{width:min(100%,440px)}.card{padding:clamp(24px,7vw,42px);background:#111d2b;border:1px solid #35475a;border-radius:20px;box-shadow:0 24px 64px #0007}.brand{display:flex;gap:13px;align-items:center;margin-bottom:28px}.icon{width:44px;height:44px;color:#7be4c1;display:grid;place-items:center;background:#143631;border:1px solid #285950;border-radius:12px}.name{font-weight:750;letter-spacing:.02em}.tag{font-size:.76rem;color:#bbc9d8}.card h1{margin:0 0 8px;font-size:clamp(1.65rem,6vw,2rem);letter-spacing:-.035em;line-height:1.15}.card p{margin:0 0 20px;color:#bfccda;font-size:.95rem}label{font-size:.88rem;font-weight:650;display:block;margin-bottom:6px}input,button{width:100%;min-height:48px;border-radius:9px;font:inherit}input{padding:10px 13px;color:inherit;border:1px solid #617285;background:#0a1421;letter-spacing:.12em}button{border:1px solid transparent;background:#8ee9cc;color:#0a241e;font-weight:750;margin-top:14px;cursor:pointer}button:hover{background:#b0f6e2}button:focus-visible,input:focus-visible{outline:3px solid #a8d8ff;outline-offset:3px}.card .error{border:1px solid #a45c60;border-radius:8px;padding:8px 10px;margin:0 0 16px;background:#3d202c;color:#ffe0e2}.footer{text-align:center;color:#aebed0;margin-top:15px;font-size:.78rem}@media(max-width:360px){body{padding:14px}}
 </style></head><body><main><section class="card" aria-labelledby="title"><div class="brand"><span class="icon" aria-hidden="true"><svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="m4 17 6-6 4 4 6-7m-5 0h5v5"/></svg></span><div><div class="name">Project Workspace</div><div class="tag">Private access</div></div></div><h1 id="title">Sign in to Project Workspace</h1><p>${prompt}</p>${error?'<p class="error" role="alert">'+error+'</p>':''}<form method="post" action="/access"><label for="username">Username</label><input id="username" name="username" type="text" autocomplete="username" autocapitalize="off" spellcheck="false" maxlength="32" required style="margin-bottom:12px;letter-spacing:normal"><label for="access-key">${label}</label><input id="access-key" name="key" type="password" autocomplete="current-password"${input} required><button type="submit">Open dashboard</button></form></section><div class="footer">Owner access only.</div></main></body></html>`;
 return reply(body,status,'text/html; charset=utf-8',{'Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",...more});
}
const cookie=(value,maxAge)=>cookieName+'='+value+'; Path=/; Max-Age='+maxAge+'; HttpOnly; Secure; SameSite=Strict';
const redir=(key,maxAge)=>reply(null,303,'text/plain; charset=utf-8',{'Location':'/','Set-Cookie':cookie(key,maxAge)});
async function boundedForm(req){
 if(!/^application\/x-www-form-urlencoded(?:;|$)/i.test(req.headers.get('Content-Type')??'')||!req.body||Number(req.headers.get('Content-Length')??0)>128)return null;
 const reader=req.body.getReader();const buf=new Uint8Array(128);let pos=0;
 try{for(;;){const v=await reader.read();if(v.done)break;if(pos+v.value.length>128){await reader.cancel();return null;}buf.set(v.value,pos);pos+=v.value.length;}}
 finally{reader.releaseLock();}
 const form=new URLSearchParams(new TextDecoder().decode(buf.subarray(0,pos)));return form;
}
async function matchKey(given,wanted){
 const [a,b]=await Promise.all([given,wanted].map(s=>crypto.subtle.digest('SHA-256',enc.encode(s))));
 let diff=0;const x=new Uint8Array(a),y=new Uint8Array(b);for(let i=0;i<32;i++)diff|=x[i]^y[i];return diff===0;
}
const cfg=env=>/^[A-Za-z0-9_-]{43}$/.test(env.ACCESS_SESSION_SECRET??'')&&env.PRIVATE?.get;
async function signing(env){
 const seed=bytes(env.ACCESS_SESSION_SECRET);
 const prefix=enc.encode('workspace-owner-sessions-v2');
 const raw=new Uint8Array(seed.length+prefix.length);
 raw.set(seed);raw.set(prefix,seed.length);
 return crypto.subtle.importKey('raw',await crypto.subtle.digest('SHA-256',raw),{name:'HMAC',hash:'SHA-256'},false,['sign','verify']);
}
const namePattern=/^[a-z][a-z0-9_-]{2,31}$/;
const strongPassword=/^[A-Za-z0-9_-]{22}$/;
const macFor=async(key,value)=>b64(new Uint8Array(await crypto.subtle.sign('HMAC',key,enc.encode(value))));

async function accountSignIn(req,env,key,origin,limit){
 const form=await boundedForm(req);
 const names=form?.getAll('username'), passwords=form?.getAll('key');
 if(names?.length!==1||passwords?.length!==1||!namePattern.test(names[0])||!strongPassword.test(passwords[0]))return null;
 if(!await limit(env.ACCESS_DB,key,'account','owner',5))return null;
 const row=await env.ACCESS_DB.prepare('SELECT username,password_tag,password_salt,session_version FROM workspace_owner WHERE id=1 AND enabled=1').first();
 if(!row||!strongPassword.test(row.password_salt??'')||!strongPassword.test(row.session_version??'')||!/^[A-Za-z0-9_-]{43}$/.test(row.password_tag??''))return null;
 const input=await crypto.subtle.importKey('raw',enc.encode(passwords[0]),'PBKDF2',false,['deriveBits']);
 const digest=await crypto.subtle.deriveBits({name:'PBKDF2',salt:bytes(row.password_salt),iterations:100000,hash:'SHA-256'},input,256);
 const accepted=await matchKey(b64(new Uint8Array(digest)),row.password_tag);
 if(!accepted||names[0]!==row.username)return null;
 return createAccountToken(key,origin,row.username,row.session_version);
}
async function createAccountToken(key,origin,n,version){
 const body=[n,version,expires()+accountPeriod,b64(crypto.getRandomValues(new Uint8Array(16)))].join('.');
 return 'A.'+body+'.'+await macFor(key,'account-session|'+origin+'|'+body);
}
async function validateAccount(req,env,key,origin){
 const values=(req.headers.get('Cookie')??'').split(';').map(x=>x.trim()).filter(x=>x.startsWith(cookieName+'='));
 if(values.length!==1)return false;
 const s=values[0].slice(cookieName.length+1);
 const p=/^A\.([a-z][a-z0-9_-]{2,31})\.([A-Za-z0-9_-]{22})\.(\d{10})\.([A-Za-z0-9_-]{22})\.([A-Za-z0-9_-]{43})$/.exec(s);
 if(!p)return false;
 const [,n,version,exp,nonce,signature]=p, now=expires();
 if(Number(exp)<=now||Number(exp)>now+accountPeriod)return false;
 if(!await crypto.subtle.verify('HMAC',key,bytes(signature),enc.encode('account-session|'+origin+'|'+[n,version,exp,nonce].join('.'))))return false;
 const row=await env.ACCESS_DB.prepare('SELECT username FROM workspace_owner WHERE id=1 AND username=?1 AND session_version=?2 AND enabled=1').bind(n,version).first();
 return row?{username:n,version,remaining:Number(exp)-now}:null;
}
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
export function createApp({limit=limiter,upstoxFetch=(url,opts)=>fetch(url,opts),page=dashboardHTML}={}){
 return {async fetch(req,env){
  try{
   const u=new URL(req.url),p=u.pathname;
   if(env.ENABLE_ACCESS!=='yes'||u.origin!==env.SITE_ORIGIN||u.protocol!=='https:'||!cfg(env)||!env.ACCESS_DB?.prepare)return reply('Access is not configured.',503);
   if(p==='/_publish/market-impact.json'){
    if(req.method!=='PUT'||!/^[A-Za-z0-9_-]{43}$/.test(env.PUBLISH_TOKEN??''))return reply('Not found.',404);
    const auth=req.headers.get('Authorization')??'';
    if(!/^Bearer [A-Za-z0-9_-]{43}$/.test(auth)||!await matchKey(auth.slice(7),env.PUBLISH_TOKEN))return reply('Forbidden.',403);
    const size=Number(req.headers.get('Content-Length'));
    if(!Number.isSafeInteger(size)||size<1||size>32768)return reply('Invalid edition size.',413);
    let news;
    try{news=await req.json()}catch{return reply('Invalid edition.',400)}
    if(news?.version!==1||!Array.isArray(news.items)||news.items.length>4||!Number.isFinite(Date.parse(news.checked_at)))return reply('Invalid edition.',400);
    await env.PRIVATE.put('market-impact.json',JSON.stringify(news));
    return reply(null,204);
   }
   if(['/_publish/upstox/read','/_publish/upstox/result','/_publish/upstox/state'].includes(p))return await ownerScanJob(req,env,p);
   const key=await signing(env);
   if(req.method==='POST'){
    if(req.headers.get('Origin')!==u.origin)return reply('Forbidden.',403);
    if(p==='/logout'){
     const current=await validateAccount(req,env,key,u.origin);
     if(current){
      const next=b64(crypto.getRandomValues(new Uint8Array(16)));
      await env.ACCESS_DB.prepare('UPDATE workspace_owner SET session_version=?1 WHERE id=1 AND username=?2 AND session_version=?3').bind(next,current.username,current.version).run();
     }
     return redir('',0);
    }
    if(p!=='/access')return reply('Not found.',404);
    const ip=req.headers.get('CF-Connecting-IP');
    if(!ip||!(await limit(env.ACCESS_DB,key,'client',ip,5))||!(await limit(env.ACCESS_DB,key,'global','site',60)))
     return gate('Too many attempts. Wait a minute and try again.',429,{'Retry-After':'60'});
    const token=await accountSignIn(req,env,key,u.origin,limit);
    return token?redir(token,accountPeriod):gate('Sign-in failed. Check your username and password.',403);
   }
   if(!['GET','HEAD'].includes(req.method))return reply('Method not allowed.',405);
   const landing=p==='/'||p==='/index.html';
   if(!landing&&p!=='/owner'&&p!=='/market-impact.json')return reply('Not found.',404);
   const signedIn=await validateAccount(req,env,key,u.origin);
   if(!signedIn){
    if(landing)return req.method==='HEAD'?reply(null,200,'text/html; charset=utf-8'):gate();
    return reply('Sign in required.',401);
   }
   const view=u.searchParams.get('data');
   if(landing||p==='/owner'&&!view){
    const mode=u.searchParams.get('mode');
    return reply(null,303,'text/plain',{'Location':'/owner?data=upstox-scan'+(['delivery','intraday'].includes(mode)?'&mode='+mode:'')});
   }
   if(p==='/market-impact.json'){
    const edition=await env.PRIVATE.get('market-impact.json','json');
    if(edition?.version!==1||!Array.isArray(edition.items))return reply('No news edition.',404);
    return reply(req.method==='HEAD'?null:JSON.stringify(edition),200,'application/json');
   }
   if(['upstox-scan','upstox-data','upstox-directory','upstox-report'].includes(view))return await ownerDashboard(req,env,u,page);
   if(view==='upstox'){
    if(req.method==='GET'&&!await limit(env.ACCESS_DB,key,'owner-upstox',signedIn.username,12))return reply('Try again in one minute.',429);
    return await upstoxPage(req,env,u,upstoxFetch);
   }
   return reply('Not found.',404);
  }catch{return reply('Access temporarily unavailable.',503);}
 }};
}
export default createApp();

const upstoxAllow = new Map([
 ['NIFTY50',['Nifty 50','NSE_INDEX|Nifty 50']],
 ['RELIANCE',['Reliance Industries','NSE_EQ|INE002A01018']],
 ['INFY',['Infosys','NSE_EQ|INE009A01021']],
 ['TCS',['Tata Consultancy Services','NSE_EQ|INE467B01029']]
]);
const indiaDate = new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Kolkata',year:'numeric',month:'2-digit',day:'2-digit'});
const dateKey = stamp => ['year','month','day'].map(k=>indiaDate.formatToParts(new Date(stamp)).find(p=>p.type===k).value).join('-');
const indiaBar = new Intl.DateTimeFormat('en-IN',{timeZone:'Asia/Kolkata',dateStyle:'medium',timeStyle:'short'});
const fmtPrice = new Intl.NumberFormat('en-IN',{minimumFractionDigits:2,maximumFractionDigits:2});
function upstoxBars(payload,now,mode) {
 if(payload?.status!=='success'||!Array.isArray(payload.data?.candles))throw Error('INVALID');
 const parsed=new Map(), conflicts=new Set();
 for(const row of payload.data.candles){
  if(!Array.isArray(row)||row.length<6||typeof row[0]!=='string'||!/[+-]\d\d:\d\d$|Z$/.test(row[0]))continue;
  const [op,hi,lo,cl,volume]=row.slice(1,6);
  const stamp=Date.parse(row[0]);
  if(![stamp,op,hi,lo,cl,volume].every(Number.isFinite)||lo<=0||volume<0||hi<Math.max(op,cl,lo)||lo>Math.min(op,cl))continue;
  if(mode==='intraday'&&(dateKey(stamp)!==dateKey(now)||stamp+300000>now))continue;
  if(mode==='daily'&&dateKey(stamp)>=dateKey(now))continue;
  const item=[op,hi,lo,cl,volume];
  if(parsed.has(stamp)&&JSON.stringify(item)!==JSON.stringify(parsed.get(stamp)))conflicts.add(stamp);
  parsed.set(stamp,item);
 }
 return [...parsed.entries()].filter(([stamp])=>!conflicts.has(stamp)).sort((a,b)=>b[0]-a[0]);
}
async function upstoxPage(req,env,u,request) {
 const csp={'Content-Security-Policy':"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",'Referrer-Policy':'no-referrer'};
 if(req.method==='HEAD')return reply(null,200,'text/html; charset=utf-8',csp);
 const symbol=u.searchParams.get('stock')||'RELIANCE';
 const mode=u.searchParams.get('bars')||'daily';
 if(!upstoxAllow.has(symbol)||!['daily','intraday'].includes(mode))return reply('Unknown instrument or timeframe.',400);
 const secret=env.UPSTOX_ANALYTICS_TOKEN;
 const now=Date.now(), [name,instrument]=upstoxAllow.get(symbol);
 let status=200,message='',bars=[];
 if(typeof secret!=='string'||secret.trim()!==secret||secret.length<20||secret.length>4096){
  status=503; message='The Upstox Analytics Token is not configured.';
 }else{
  const key=encodeURIComponent(instrument);
  const api='https://api.upstox.com/v3/historical-candle';
  const path=mode==='intraday'?'/intraday/'+key+'/minutes/5':
   '/'+key+'/days/1/'+dateKey(now-86400000)+'/'+dateKey(now-20*86400000);
  let step='request';
  try{
   const controller=new AbortController();
   const timer=setTimeout(()=>controller.abort(),12000);
   let result;
   try {result=await request(api+path,{method:'GET',headers:{Accept:'application/json',Authorization:'Bearer '+secret,'Cache-Control':'no-store',Pragma:'no-cache'},
    redirect:'manual',cf:{cacheTtl:0,cacheEverything:false},signal:controller.signal});}
   finally{clearTimeout(timer);}
   step='response';
   if(result.status===401||result.status===403){
    status=503;message='Upstox rejected the credential. Check that it is an active Analytics Token.';
   }else if(result.status===429){
    status=503;message='Upstox rate limit reached. Try again in a minute.';
   }else if(!result.ok){
    status=503;message='Upstox returned HTTP '+result.status+'.';
   }else{
    bars=upstoxBars(await result.json(),now,mode);
    message=bars.length?'Connection verified. Most recent completed bar shown first.':
     mode==='intraday'?'Connection verified. No completed 5-minute candle for today yet.':'Connection verified. No recent completed daily candles returned.';
   }
  }catch{status=503;message=step==='request'?'Cloudflare could not reach the Upstox API.':'Upstox returned a response the feed could not read.';}
 }
 const option=(value,label,active)=>'<option value="'+esc(value)+'"'+(active?' selected':'')+'>'+esc(label)+'</option>';
 const opts=[...upstoxAllow].map(([s,[label]])=>option(s,label,s===symbol)).join('');
 const choose='<form method="get" action="/owner"><input type="hidden" name="data" value="upstox"><label>Instrument <select name="stock">'+opts+
  '</select></label><label> candles <select name="bars">'+option('daily','Completed daily',mode==='daily')+
  option('intraday','5-minute',mode==='intraday')+'</select></label><button>Check feed</button></form>';
 const rows=bars.slice(0,6).map(([stamp,[o,h,l,c,v]])=>'<tr><td>'+esc(mode==='intraday'?indiaBar.format(stamp):dateKey(stamp))+'</td>'+
  [o,h,l,c,v].map((n)=>'<td>'+fmtPrice.format(n)+'</td>').join('')+'</tr>').join('');
 const html='<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Connection | Project Workspace</title><style>'+
  ':root{color-scheme:dark;font:16px/1.5 system-ui;background:#0a1019;color:#e9f1f9}body{padding:1.2rem;margin:auto;max-width:56rem}a{color:#addaff}header{display:flex;justify-content:space-between;gap:.5rem;flex-wrap:wrap}main{margin-top:1rem;padding:1rem;border:1px solid #35475a;border-radius:12px;background:#111d2b}h1{line-height:1.2;margin:0 0 .6rem}form{display:flex;gap:.65rem;align-items:center;flex-wrap:wrap}select,button{font:inherit;padding:.35rem;border-radius:.35rem}p{color:#b8c8d9}.tab{overflow:auto}table{width:100%;border-collapse:collapse}th,td{border-bottom:1px solid #35475a;text-align:right;padding:.5rem;white-space:nowrap}th:first-child,td:first-child{text-align:left}.state{color:#8ee9cc}.wait{color:#ffd393}</style><body>'+
  '<header><span>PROJECT WORKSPACE · OWNER ONLY</span><a href="/owner">Owner panel</a><a href="/">Dashboard</a></header><main><h1>Connection status</h1>'+
  '<p>Read-only connection check.</p>'+choose+
  '<p class="'+(status===200?'state':'wait')+'" role="status">'+esc(name)+' · '+esc(message)+'</p>'+
  (rows?'<div class="tab"><table><thead><tr><th>Bar (IST)</th><th>Open</th><th>High</th><th>Low</th><th>Close</th><th>Volume</th></tr></thead><tbody>'+rows+'</tbody></table></div>':'')+
  '<p>Checked '+esc(indiaBar.format(now))+' IST. Upstox data is for your personal use only.</p></main></body></html>';
 return reply(html,status,'text/html; charset=utf-8',csp);
}


const ownerScanKeys={intraday:'owner-upstox/intraday.json',delivery:'owner-upstox/delivery.json'};
const candlePath=/^\/v3\/historical-candle\/(?:intraday\/)?NSE_(?:EQ%7C[A-Z0-9]{12}|INDEX%7C(?:Nifty%20(?:50|Bank|IT|Auto|Pharma|FMCG|Metal|Realty|Energy)|India%20VIX))\/(?:minutes\/5|days\/1)(?:\/20\d\d-\d\d-\d\d\/20\d\d-\d\d-\d\d)?$/i;
async function ownerScanJob(req,env,p) {
 if(req.method!=='POST'||!env.PRIVATE?.put||!/^[A-Za-z0-9_-]{43}$/.test(env.PUBLISH_TOKEN??''))return reply('Not found.',404);
 const got=req.headers.get('Authorization')??'';
 if(!/^Bearer [A-Za-z0-9_-]{43}$/.test(got))return reply('Forbidden.',403);
 const h=await crypto.subtle.importKey('raw',enc.encode(env.PUBLISH_TOKEN),{name:'HMAC',hash:'SHA-256'},false,['sign']);
 const scoped=await macFor(h,'daily-scan:owner-upstox-job:v1');
 if(!await matchKey(got.slice(7),scoped))return reply('Forbidden.',403);
 const len=req.headers.get('Content-Length')||'';
 const upper=p.endsWith('/result')?1500000:512;
 if(!/^\d{1,7}$/.test(len)||+len<1||+len>upper||!req.body)return reply('Invalid size.',413);
 const reader=req.body.getReader(),chunks=[];
 let total=0;
 try{for(;;){const part=await reader.read();if(part.done)break;total+=part.value.length;if(total>+len){await reader.cancel();return reply('Invalid size.',413);}chunks.push(part.value);}}
 finally{reader.releaseLock();}
 if(total!==+len)return reply('Invalid size.',400);
 const all=new Uint8Array(total);let pos=0; for(const chunk of chunks){all.set(chunk,pos);pos+=chunk.length;}
 let json;
 try{json=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(all));}catch{return reply('Invalid JSON.',400);}
 if(p.endsWith('/state')){
  if(!json||!Object.hasOwn(ownerScanKeys,json.mode))return reply('Invalid scan mode.',400);
  const prior=await env.PRIVATE.get(ownerScanKeys[json.mode],'json')||{};
  return reply(JSON.stringify({dashboard_history:ownerArray(prior.dashboard_history),
   outcomes:ownerArray(prior.outcomes), outcome_sessions:prior.outcome_sessions||{},events:ownerArray(prior.events),
   healthy_scan_session:prior.healthy_scan_session??null,
   opening_liquidity_symbols:ownerArray(prior.opening_liquidity_symbols),opening_liquidity_session:prior.opening_liquidity_session??null,
   indices:prior.indices||{},report_files:ownerArray(prior.report_files)}),200,'application/json');
 }
 if(p.endsWith('/read')){
  if(['quotes','chain','key-ratios','income-statement','cash-flow','balance-sheet'].includes(json?.resource)){
   const resource=json.resource;
   let url;
   if(resource==='quotes'){
    if(!Array.isArray(json.keys)||!json.keys.length||json.keys.length>17||
       !json.keys.every(k=>typeof k==='string'&&/^(?:(?:NSE|BSE)_EQ[|]IN[A-Z0-9]{10}|NSE_FO[|][0-9]{1,10})$/.test(k)))return reply('Invalid quote keys.',400);
    url=new URL('https://api.upstox.com/v2/market-quote/quotes');
    url.searchParams.set('instrument_key',[...new Set(json.keys)].join(','));
   }else if(resource==='chain'){
    if(typeof json.expiry!=='string'||!/^20[0-9]{2}-[0-9]{2}-[0-9]{2}$/.test(json.expiry))return reply('Invalid expiry.',400);
    url=new URL('https://api.upstox.com/v2/option/chain');
    url.searchParams.set('instrument_key','NSE_INDEX|Nifty 50');
    url.searchParams.set('expiry_date',json.expiry);
   }else{
    if(typeof json.isin!=='string'||!/^IN[A-Z0-9]{10}$/.test(json.isin))return reply('Invalid ISIN.',400);
    url=new URL('https://api.upstox.com/v2/fundamentals/'+json.isin+'/'+resource);
    if(resource!=='key-ratios')url.search='type=consolidated&fs=true'+(resource==='income-statement'?'&time_period=yearly':'');
   }
   const token=env.UPSTOX_ANALYTICS_TOKEN;
   if(typeof token!=='string'||token.length<20||token.trim()!==token)return reply('Feed not configured.',503);
   try{
    const r=await fetch(url,{method:'GET',headers:{Accept:'application/json',Authorization:'Bearer '+token},
      redirect:'manual',signal:AbortSignal.timeout(6000),cf:{cacheTtl:0,cacheEverything:false}});
    if(!r.ok||!r.headers.get('content-type')?.includes('json'))return reply('Feed unavailable.',r.status===429?429:502);
    return reply(r.body,200,'application/json');
   }catch{return reply('Feed unavailable.',502);}
  }
  if(json?.resource==='news'){
   const keys=json.keys;
   if(!Array.isArray(keys)||!keys.length||keys.length>10||keys.some(x=>typeof x!=='string'||!/^NSE_EQ\|[A-Z0-9]{12}$/.test(x)))return reply('Invalid news keys.',400);
   const token=env.UPSTOX_ANALYTICS_TOKEN;
   if(typeof token!=='string'||token.length<20||token.trim()!==token)return reply('Feed not configured.',503);
   const news=new URL('https://api.upstox.com/v2/news');
   news.searchParams.set('category','instrument_keys');
   news.searchParams.set('instrument_keys',[...new Set(keys)].join(','));
   news.searchParams.set('page_size','20');
   try{
    const resp=await fetch(news,{headers:{Accept:'application/json',Authorization:'Bearer '+token,'Cache-Control':'no-store'},redirect:'manual',cf:{cacheTtl:0,cacheEverything:false}});
    return resp.ok?reply(resp.body,200,'application/json'):reply('Stock news unavailable.',502);
   }catch{return reply('Stock news unavailable.',502);}
  }
  if(!json||typeof json.path!=='string'||!candlePath.test(json.path))return reply('Invalid candle path.',400);
  const [,tail]=json.path.split('/historical-candle/');
  if(tail.startsWith('intraday/')!==!/\d{4}-\d{2}-\d{2}$/.test(tail))return reply('Invalid date range.',400);
  if(tail.startsWith('intraday/')&&!tail.endsWith('/minutes/5')&&!tail.endsWith('/days/1'))return reply('Invalid interval.',400);
  const match=tail.match(/(20\d\d-\d\d-\d\d)\/(20\d\d-\d\d-\d\d)$/);
  if(match){
   const end=Date.parse(match[1]),start=Date.parse(match[2]);
   if(!Number.isFinite(end)||!Number.isFinite(start)||end<start||end>Date.now()||
      end-start>(tail.includes('/minutes/')?30:750)*86400000)return reply('Invalid date range.',400);
  }
  const token=env.UPSTOX_ANALYTICS_TOKEN;
  if(typeof token!=='string'||token.length<20||token.trim()!==token)return reply('Feed not configured.',503);
  let response;
  try{response=await fetch('https://api.upstox.com'+json.path,{headers:{Accept:'application/json',Authorization:'Bearer '+token,'Cache-Control':'no-store',Pragma:'no-cache'},redirect:'manual',cf:{cacheTtl:0,cacheEverything:false}});}
  catch{return reply('Upstox unreachable.',502);}
  if(response.status===401||response.status===403)return reply('Upstox rejected the Analytics Token.',401);
  if(response.status===429)return reply('Upstox rate limit.',429);
  if(!response.ok||!response.headers.get('Content-Type')?.includes('json'))return reply('Feed unavailable.',502);
  return reply(response.body,200,'application/json');
 }
 if(json?.kind==='research')return await storeOwnerResearch(env,json);
 if(!json||!Object.hasOwn(ownerScanKeys,json.mode)||json.data_source!=='Upstox V3 OHLCV'||
   !['WAIT','BUY','WATCH','DO NOT BUY'].includes(json.status)||!Number.isFinite(Date.parse(json.time_ist))||
   !Array.isArray(json.signals)||!Array.isArray(json.lookup))return reply('Invalid scan result.',400);
 const previous=await env.PRIVATE.get(ownerScanKeys[json.mode],'json');
 if(previous&&Date.parse(previous.time_ist)>Date.parse(json.time_ist))return reply('Newer result exists.',409);
 json.dashboard_history=nextOwnerHistory(json,previous);
 json.healthy_scan_session=json.status!=='WAIT'&&json.candle_end?String(json.session??json.time_ist).slice(0,10):previous?.healthy_scan_session??null;
 const archive=new Set(ownerArray(previous?.report_files).filter(n=>dashboardOwnerPdf.test(n)));
 if(json.private_pdf){
  const expected='upstox_'+json.mode+'_'+String(json.session??json.time_ist).slice(0,10)+'.pdf';
  const {name,base64}=json.private_pdf;
  if(name!==expected||!dashboardOwnerPdf.test(name)||typeof base64!=='string'||base64.length>300000||
   !/^[A-Za-z0-9+/]+={0,2}$/.test(base64))return reply('Invalid private PDF.',400);
  let binary;try{binary=atob(base64);}catch{return reply('Invalid private PDF.',400);}
  if(!binary.startsWith('%PDF-'))return reply('Invalid private PDF.',400);
  await env.PRIVATE.put('owner-upstox/reports/'+name,Uint8Array.from(binary,c=>c.charCodeAt(0)));
  archive.add(name);delete json.private_pdf;
 }
 json.report_files=[...archive].sort().reverse().slice(0,100);
 for(const field of ['outcomes','outcome_sessions','entry_hit_rate','performance','events','indices','opening_liquidity_symbols','opening_liquidity_session'])
  if(!Object.hasOwn(json,field)&&previous?.[field]!==undefined)json[field]=previous[field];
 await env.PRIVATE.put(ownerScanKeys[json.mode],enc.encode(JSON.stringify(json)));
 return reply(null,204);
}
const ownerDashboardHolidays={"2026-01-26":"Republic Day","2026-03-03":"Holi","2026-03-26":"Ram Navami","2026-03-31":"Mahavir Jayanti","2026-04-03":"Good Friday","2026-04-14":"Ambedkar Jayanti","2026-05-01":"Maharashtra Day","2026-05-28":"Bakri Id","2026-06-26":"Muharram","2026-09-14":"Ganesh Chaturthi","2026-10-02":"Gandhi Jayanti","2026-10-20":"Dussehra","2026-11-10":"Diwali Balipratipada","2026-11-24":"Guru Nanak Jayanti","2026-12-25":"Christmas"};
const dashboardOwnerPdf=/^upstox_(?:(?:backtest_)?(?:intraday|delivery)_20\d\d-\d\d-\d\d|learning_latest)\.pdf$/;
const ownerArray=(x)=>Array.isArray(x)?x:[];
function nextOwnerHistory(snap,previous) {
 const old=ownerArray(previous?.dashboard_history);
 const entries=new Map(old.map(r=>[r.session+'/'+r.symbol,r]));
 if(snap.status==='BUY'){
  const day=String(snap.session||snap.time_ist).slice(0,10);
  for(const row of ownerArray(snap.signals).slice(0,500)){
   const symbol=row.sym||row.symbol;
   if(row.side!=='BUY'||typeof symbol!=='string'||!Number.isFinite(Number(row.enter??row.entry)))continue;
   const record={symbol,time_ist:row.time_ist||snap.time_ist,session:day,side:'BUY',
    entry:row.enter??row.entry,stop:row.stop,target1:row.t1??row.target1,target2:row.t2??row.target2,
    score:row.score,setup:row.setup,groww_url:row.groww_url};
   if(!entries.has(day+'/'+symbol))entries.set(day+'/'+symbol,record);
  }
 }
 return [...entries.values()].sort((a,b)=>String(b.time_ist).localeCompare(String(a.time_ist))).slice(0,1000);
}
const ownerFresh=(snap)=>snap?.data_source==='Upstox V3 OHLCV'?snap:{};
function ownerModeModel(snapshot, today, mode) {
 const s=ownerFresh(snapshot),h=ownerArray(s.dashboard_history),
  rows=h.filter(r=>r.session===(mode==='delivery'?s.session:today)),when=s.time_ist??null;
 const pdf=ownerArray(s.report_files).filter(n=>dashboardOwnerPdf.test(n));
 const e=when?[{id:'upstox-'+mode+'-'+when,time_ist:when,type:s.status==='WAIT'?'DATA_WARNING':s.status==='BUY'?'BUY':'DO_NOT_BUY',title:'Upstox '+mode,message:s.metrics?.reason||'Owner scan published.'}]:[];
 const snapshotSafe={...s};
 delete snapshotSafe.dashboard_history;
 delete snapshotSafe.indices;
 delete snapshotSafe.holidays;
 delete snapshotSafe.calendar_years;
 delete snapshotSafe.report_files;
 delete snapshotSafe.outcomes;
 delete snapshotSafe.outcome_sessions;
 delete snapshotSafe.entry_hit_rate;
 delete snapshotSafe.performance;
 delete snapshotSafe.backtest;
 return {snapshot:snapshotSafe,rows,history:h,history_total:h.length,outcome_date:s.outcome_date??s.session,events:[...e,...ownerArray(s.events)].slice(0,100),
  system:{status:s.status||'WAIT',heartbeat_ist:when,time_ist:when,last_successful_scan_ist:s.status!=='WAIT'&&s.candle_end?when:null},
  entry_hit_rate:s.entry_hit_rate||{},report_files:pdf,outcomes:ownerArray(s.outcomes),performance:s.performance||{},backtest:s.backtest||{}};
}
async function ownerDashboard(req,env,u,page) {
 const path=u.searchParams.get('data');
 if(path==='upstox-scan'){
  if(!page)return reply('Dashboard unavailable.',503);
  return reply(req.method==='HEAD'?null:page,200,'text/html; charset=utf-8',{'Content-Security-Policy':
    "default-src 'none'; script-src 'unsafe-inline' https://cdn.jsdelivr.net; style-src 'unsafe-inline'; img-src 'self' data:; connect-src 'self' https://cdn.jsdelivr.net; worker-src blob: 'self' https://cdn.jsdelivr.net; frame-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"});
 }
 if(path==='upstox-report'){
  const name=u.searchParams.get('name')||'';
  if(!dashboardOwnerPdf.test(name))return reply('Not found.',404);
  const pdf=await env.PRIVATE.get('owner-upstox/reports/'+name,'arrayBuffer');
  return pdf?reply(req.method==='HEAD'?null:pdf,200,'application/pdf',{'Content-Disposition':'inline; filename="'+name+'"'}):reply('Not found.',404);
 }
 if(path==='upstox-directory'){
  const snap=ownerFresh(await env.PRIVATE.get(ownerScanKeys.delivery,'json'));
  const doc={members:snap.lookup};
  if(!doc||!Array.isArray(doc.members))return reply('Not found.',404);
  const members=doc.members.filter(x=>typeof x?.symbol==='string'&&typeof x?.name==='string')
   .map(x=>({symbol:x.symbol,name:x.name,series:typeof x.series==='string'?x.series:'EQ'})).slice(0,500);
  return reply(req.method==='HEAD'?null:JSON.stringify({version:1,index:'Nifty 500',members}),200,'application/json');
 }
 const [a,b]=await Promise.all([env.PRIVATE.get(ownerScanKeys.intraday,'json'),env.PRIVATE.get(ownerScanKeys.delivery,'json')]);
 const ia=ownerFresh(a),ib=ownerFresh(b),today=dateKey(Date.now());
 const selected=[ia,ib].sort((x,y)=>String(y.time_ist??'').localeCompare(String(x.time_ist??'')));
 const hol=selected.find(x=>x.holidays&&Object.keys(x.holidays).length)?.holidays||ownerDashboardHolidays;
 const years=selected.find(x=>Array.isArray(x.calendar_years)&&x.calendar_years.length)?.calendar_years||['2026'];
 const [historicalI,historicalD,learning]=await Promise.all(['backtest_intraday','backtest_delivery','learning'].map(scope=>env.PRIVATE.get('owner-upstox/research/'+scope+'.json','json')));
 const model={...ownerModeModel(ia,today,'intraday'),market_data_source:'Upstox',now:new Date().toISOString(),day:today,
  indices:selected.find(x=>x.indices&&Object.keys(x.indices).length)?.indices||{},holidays:hol,calendar_years:years,
  delivery:ownerModeModel(ib,today,'delivery')};
 for(const [m,r] of [[model,historicalI],[model.delivery,historicalD]]){
  if(r?.backtest)m.backtest=r.backtest;
  const names=new Set([...m.report_files,...ownerArray(r?.files),...ownerArray(learning?.files)].filter(x=>dashboardOwnerPdf.test(x)));
  m.report_files=[...names].sort().reverse();
 }
 return reply(req.method==='HEAD'?null:JSON.stringify(model),200,'application/json');
}

async function storeOwnerResearch(env,row) {
 const scope=row.scope;
 if(!['learning','backtest_intraday','backtest_delivery'].includes(scope)||!/^20\d{2}-\d{2}-\d{2}$/.test(row.asof??''))
  return reply('Invalid research metadata.',400);
 const name=row.private_pdf?.name??'', data=row.private_pdf?.base64??'';
 const basename=scope==='learning'?'upstox_learning_latest.pdf':'upstox_'+scope+'_'+row.backtest?.session+'.pdf';
 if(name!==basename||!dashboardOwnerPdf.test(name)||typeof data!=='string'||data.length>300000||!/^[A-Za-z0-9+/]+={0,2}$/.test(data))
  return reply('Invalid research PDF.',400);
 let binary;
 try {binary=atob(data);}catch{return reply('Invalid research PDF.',400);}
 if(!binary.startsWith('%PDF-'))return reply('Invalid research PDF.',400);
 const key='owner-upstox/research/'+scope+'.json';
 const prior=await env.PRIVATE.get(key,'json');
 if(prior?.asof>row.asof)return reply('Newer research exists.',409);
 await env.PRIVATE.put('owner-upstox/reports/'+name,Uint8Array.from(binary,c=>c.charCodeAt(0)));
 const files=[...new Set([name,...ownerArray(prior?.files).filter(n=>dashboardOwnerPdf.test(n))])].sort().reverse().slice(0,30);
 await env.PRIVATE.put(key,enc.encode(JSON.stringify({asof:row.asof,files,backtest:row.backtest||null,evidence:row.evidence||null})));
 return reply(null,204);
}
