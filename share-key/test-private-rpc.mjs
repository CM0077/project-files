
import assert from 'node:assert/strict';
import {createApp} from './private-worker.mjs';
const keyRaw='p'.repeat(43), origin='https://portal.example';
const enc=new TextEncoder();
const k=await crypto.subtle.importKey('raw',enc.encode(keyRaw),{name:'HMAC',hash:'SHA-256'},false,['sign']);
const scoped=Buffer.from(await crypto.subtle.sign('HMAC',k,enc.encode('daily-scan:owner-upstox-job:v1'))).toString('base64url');
const stored=new Map();
const env={ENABLE_ACCESS:'yes',ENABLE_PIN_ACCOUNTS:'yes',ACCESS_SESSION_SECRET:'a'.repeat(43),PUBLISH_TOKEN:keyRaw,SITE_ORIGIN:origin,ACTIVITY_OWNER_USERNAME:'owner',
 PRIVATE:{get:async (x,t)=>{const v=stored.get(x);return v&&t==='json'?JSON.parse(new TextDecoder().decode(v)):v;},put:async (p,v)=>stored.set(p,v)},
 ACCESS_DB:{prepare:()=>({bind(){return this},first:async()=>({username:'owner'})})}};
const app=createApp();
function req(path,body,key=scoped){
 const s=JSON.stringify(body);
 return new Request(origin+path,{method:'POST',body:s,headers:{Authorization:'Bearer '+key,'Content-Length':String(Buffer.byteLength(s)),'Content-Type':'application/json'}});
}
let r=await app.fetch(req('/_publish/upstox/read',{path:'/v3/historical-candle/intraday/NSE_EQ%7CINE002A01018/minutes/5'},keyRaw),env);
assert.equal(r.status,403);
for(const path of ['/v3/orders','https://api.upstox.com','/v3/historical-candle/intraday/NSE_EQ%7CINE002A01018/days/2','/v3/historical-candle/NSE_EQ%7CINE002A01018/minutes/5/2026-12-15/2025-12-15']){
 r=await app.fetch(req('/_publish/upstox/read',{path}),env);assert.equal(r.status,400);
}
r=await app.fetch(req('/_publish/upstox/read',{path:'/v3/historical-candle/intraday/NSE_EQ%7CINE002A01018/minutes/5'}),env);assert.equal(r.status,503);
r=await app.fetch(req('/_publish/upstox/read',{path:'/v3/historical-candle/intraday/NSE_INDEX%7CNifty%2050/days/1'}),env);assert.equal(r.status,503);
const snap={mode:'delivery',time_ist:new Date().toISOString(),data_source:'Upstox V3 OHLCV',status:'WAIT',signals:[],lookup:[],metrics:{received:0}};
r=await app.fetch(req('/_publish/upstox/result',{...snap,mode:'snapshot.json'}),env);assert.equal(r.status,400);
r=await app.fetch(req('/_publish/upstox/result',snap),env);assert.equal(r.status,204);
assert.deepEqual([...stored.keys()],['owner-upstox/delivery.json']);
r=await app.fetch(req('/_publish/upstox/result',{...snap,time_ist:'2025-12-16T01:00:00Z'}),env);assert.equal(r.status,409);
r=await app.fetch(new Request(origin+'/owner?data=upstox-scan&mode=delivery'),env);assert.equal(r.status,401);
r=await app.fetch(new Request(origin+'/owner-upstox/delivery.json'),env);assert.equal(r.status,404);
console.log('Verified isolated job permissions, fixed endpoints and stale result rejection.');
const read=body=>app.fetch(req('/_publish/upstox/read',body),env);
for(const body of [{resource:'quotes',keys:['NSE_EQ|ABC/../orders']},{resource:'chain',expiry:'bad'},
 {resource:'balance-sheet',isin:'IN1234567890/../orders'},{resource:'orders'}]){
 assert.equal((await read(body)).status,400);
}
const original=globalThis.fetch;
try{
 env.UPSTOX_ANALYTICS_TOKEN='x'.repeat(30);
 const calls=[];
 globalThis.fetch=async (url,opts)=>{
  assert.equal(url.origin,'https://api.upstox.com');
  assert.equal(opts.method,'GET');assert.equal(opts.redirect,'manual');
  calls.push(url.pathname);
  return Response.json({status:'success',data:[]});
 };
 for(const body of [{resource:'quotes',keys:['BSE_EQ|INE002A01018','NSE_FO|123']},
   {resource:'chain',expiry:'2026-12-22'},{resource:'income-statement',isin:'INE002A01018'}]){
   assert.equal((await read(body)).status,200);
 }
 assert.deepEqual(calls,['/v2/market-quote/quotes','/v2/option/chain','/v2/fundamentals/INE002A01018/income-statement']);
}finally{globalThis.fetch=original}
