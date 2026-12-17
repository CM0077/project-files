import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {execFileSync} from 'node:child_process';
import {DatabaseSync} from 'node:sqlite';
import {createApp} from './private-worker.mjs';

const site='https://portal.example';
const html=readFileSync(new URL('../dashboard.html',import.meta.url),'utf8');
const schema=readFileSync(new URL('./schema.sql',import.meta.url),'utf8');
const page=createApp({page:html});
function harness(){
 const db=new DatabaseSync(':memory:');
 db.exec(schema);
 const store=new Map();
 const accessed=[];
 const env={SITE_ORIGIN:site,ENABLE_ACCESS:'yes',ACCESS_SESSION_SECRET:'s'.repeat(43),
  PRIVATE:{get:async (name,type)=>{accessed.push(name);return store.get(name)}},
  ACCESS_DB:{prepare(sql){
   const stmt=db.prepare(sql.replace(/\?(\d+)/g,'?'));
   let args=[];
   return {bind(...a){args=a;return this},first:async()=>stmt.get(...args),run:async()=>stmt.run(...args)};
  }}};
 const provision=()=>{
  const [pw,sql]=JSON.parse(execFileSync('python',['-c',
   "import sys,json;sys.path.insert(0,'share-key');import provision;print(json.dumps(provision.provision('owner')))"],{encoding:'utf8'}));
  db.exec(sql);return pw;
 };
 const pw=provision();
 const send=(path,cookie='',body,origin=site)=>page.fetch(new Request(site+path,{
  method:body===undefined?'GET':'POST',headers:{Origin:origin,Cookie:cookie,
   'Content-Type':'application/x-www-form-urlencoded','CF-Connecting-IP':'192.0.2.1'},body}),env);
 const login=(key=pw,username='owner')=>send('/access','',new URLSearchParams({username,key}).toString());
 const device=async()=>{
  const res=await login();
  assert.equal(res.status,303);
  const c=res.headers.get('set-cookie');
  for(const flag of ['HttpOnly','Secure','SameSite=Strict','Path=/'])assert.ok(c.includes(flag));
  return c.split(';')[0];
 };
 return {db,send,device,login,provision,store,accessed,pw,env};
}
const feed='/owner?data=upstox-data',view='/owner?data=upstox-scan';
test('login wall and retirement of all shared and PIN routes',async()=>{
 const {send,accessed}=harness();
 const root=await send('/');
 assert.equal(root.status,200);
 const text=await root.text();
 assert.match(text,/Sign in to Project Workspace/);
 assert.doesNotMatch(text,/invitation|access PIN|Upstox|stock/i);
 for(const path of ['/snapshot.json','/delivery-directory.json','/reports/test.pdf','/_publish/index.html','/_owner/pin','/owner-upstox/intraday.json'])
  assert.equal((await send(path)).status,404);
 for(const path of [view,feed,'/owner?data=upstox-report&name=upstox_learning_latest.pdf','/market-impact.json'])
  assert.equal((await send(path,'__Host-screener_access=old')).status,401);
 assert.equal(accessed.length,0);
});
test('only the configured owner signs in, and credentials stay out of responses',async()=>{
 const {login,send,pw,device}=harness();
 assert.equal((await login(pw,'viewer')).status,403);
 assert.equal((await login('1234')).status,403);
 assert.equal((await login('x'.repeat(22))).status,403);
 assert.equal((await send('/access','','username=owner&key='+pw,'https://untrusted.example')).status,403);
 const session=await device();
 const landing=await send('/',session);
 assert.equal(landing.headers.get('location'),view);
 const result=await send(view,session);
 const body=await result.text();
 assert.equal(result.status,200);
 assert.ok(!body.includes(pw));
 assert.match(result.headers.get('cache-control'),/no-store/);
 assert.match(body,/Sign out everywhere/);
 assert.match(body,/Upstox · Owner only/);
 assert.doesNotThrow(()=>new Function(body.split('<script>')[1].split('</script>')[0]));
 assert.equal((await send(feed,session+'; '+session)).status,401);
 assert.equal((await send(feed,session+'a')).status,401);
});
test('sign-out revokes two independent devices, reset invalidates the old password',async()=>{
 const {send,device,login,provision}=harness();
 const a=await device(), b=await device();
 assert.notEqual(a,b);
 for(const c of [a,b])assert.equal((await send(feed,c)).status,200);
 assert.equal((await send('/logout',a,'')).status,303);
 for(const c of [a,b])assert.equal((await send(feed,c)).status,401);
 const third=await device();
 const newPassword=provision();
 assert.equal((await send(view,third)).status,401);
 assert.equal((await login()).status,403);
 assert.equal((await login(newPassword)).status,303);
});
test('only provider-scoped snapshots, lookups, and reports are available',async()=>{
 const {store,send,device,accessed}=harness();
 const c=await device();
 store.set('owner-upstox/intraday.json',{data_source:'untrusted',status:'BUY',signals:[{sym:'untrusted'}]});
 store.set('owner-upstox/delivery.json',{data_source:'Upstox V3 OHLCV',lookup:[{name:'Example',symbol:'X',price:400}]});
 const data=await (await send(feed,c)).json();
 assert.equal(data.market_data_source,'Upstox');
 assert.ok(!JSON.stringify(data).includes('untrusted'));
 const dir=await (await send('/owner?data=upstox-directory',c)).json();
 assert.deepEqual(dir.members,[{name:'Example',symbol:'X',series:'EQ'}]);
 assert.equal((await send('/owner?data=upstox-report&name=other.pdf',c)).status,404);
 store.set('owner-upstox/reports/upstox_learning_latest.pdf','%PDF-1.4');
 assert.equal((await send('/owner?data=upstox-report&name=upstox_learning_latest.pdf',c)).status,200);
 assert.ok(accessed.every(s=>s.startsWith('owner-upstox/')));
});
test('disabled accounts, high attempt rates and incorrect origins fail closed',async()=>{
 const {db,env,device,login,send}=harness();
 const c=await device();
 db.exec('UPDATE workspace_owner SET enabled=0');
 assert.equal((await send(feed,c)).status,401);
 for(let i=0;i<4;i++)assert.equal((await login()).status,403);
 assert.equal((await login()).status,429);
 env.SITE_ORIGIN='https://different.example';
 assert.equal((await send('/',c)).status,503);
});
