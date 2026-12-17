import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import assert from 'node:assert/strict';
const src=readFileSync(new URL('../dashboard.html',import.meta.url),'utf8');
function section(start,stop) {
 const a=src.indexOf(start),b=src.indexOf(stop,a);
 assert(a>=0&&b>a,start);
 return src.slice(a,b);
}
const logic=new Function('model','location','session','failed','mode','Date',
 section('const list=x=>','const plain=')+section('const norm=x=>','function decisionBadge')+
 section('const dateKey=value','const cal =')+section('function ownerView(){','function ownerHealth(){')+
 section('const scans=','const ranked=')+
 section('const verifiedGrowwSlugs','function buyNameExpires')+
 'return {scan:scans(model[mode]),slot:ownerSlot(session()),link:growwDestination("CHOICEIN")};');
const day='2026-12-16',time=h=>day+'T'+h+':00+05:30';
const daily={mode:'delivery',status:'BUY',data_source:'Upstox V3 OHLCV',session:day,
 time_ist:time('16:30'),candle_end:time('15:30'),signals:[{sym:'TEST',side:'BUY'}]};
const sample={start:'2026-08-01',end:'2026-11-17',groups:{LONG:{checked:80}}};
const intra={...daily,mode:'intraday',metrics:{phase:'EARLY',received:60},time_ist:time('09:21'),candle_end:time('09:20')};
function run(snapshot,{at='17:00',owner=true,failed=false,slots={}}={}){
 const now=Date.parse(time(at));
 class Clock extends Date {static now(){return now}}
 const model={market_data_source:owner?'Upstox':'shared',calendar_years:['2026'],[snapshot.mode]:{snapshot},
             events:[{type:'OWNER_AUDIT',days:{[day]:slots}}]};
 const location=owner?{pathname:'/owner',search:'?data=upstox-scan'}:{pathname:'/',search:''};
 const m=Number(at.slice(0,2))*60+Number(at.slice(-2));
 return logic(model,location,()=>({day,m,entries:m>=560&&m<=870,open:m>=555&&m<930}),failed,snapshot.mode,Clock);
}
test('owner Delivery signals survive both historical sample formats',()=>{
 for(const extra of [{replay:sample},{replay:{error:'Incomplete historical inputs'}},{historical_sample:sample}]){
  assert.equal(run({...daily,...extra}).scan.decision,'BUY');
 }
 assert.match(src,/available=!row\.directoryOnly&&c\.live&&!historicalScan\(c\.snap\)/);
});
test('actual and malformed replays remain unavailable',()=>{
 for(const replay of [true,'true',{},[sample],{...sample,simulated:true}]){
  assert.equal(run({...daily,replay}).scan.decision,'WAIT');
 }
});
test('stale, future, incomplete or unverified daily data cannot be current',()=>{
 for(const extra of [{session:'2026-12-15'},{time_ist:time('15:00')},{time_ist:time('18:00')},
     {candle_end:time('15:25')},{signals:[]},{status:'WAIT'},{data_source:'unknown'}]){
  assert.equal(run({...daily,replay:sample,...extra}).scan.live,false);
 }
 assert.equal(run(daily,{failed:true}).scan.live,false);
});
test('owner compatibility never changes the shared replay gate',()=>{
 assert.equal(run({...daily,replay:sample},{owner:false}).scan.live,false);
 assert.equal(run({...daily,replay:false},{owner:false}).scan.live,true);
});
test('fresh opening appears and expires on the next candle',()=>{
 assert.equal(run(intra,{at:'09:22'}).scan.live,true);
 assert.equal(run(intra,{at:'09:25'}).scan.live,false);
 assert.equal(run({...intra,replay:true},{at:'09:22'}).scan.live,false);
 assert.equal(run({...intra,metrics:{phase:'EARLY',received:0}},{at:'09:22'}).scan.live,false);
});
test('regular intraday cannot show a stale BUY while the next scan is loading',()=>{
 const r={...intra,candle_end:time('10:00'),time_ist:time('10:01'),metrics:{phase:'OPENING_RANGE',received:270}};
 assert.equal(run(r,{at:'10:03',slots:{600:'ok'}}).scan.live,true);
 assert.equal(run(r,{at:'10:05'}).scan.live,false);
 assert.equal(run(r,{at:'10:00'}).scan.live,false);
});
test('receipt status is distinct from fresh price data',()=>{
 assert.equal(run(intra,{at:'09:22'}).slot.due,null);
 for(const status of [undefined,'WAIT','late','publish error','ok']){
  assert.equal(run(intra,{at:'09:23',slots:{560:status}}).slot.missing,status!=='ok');
 }
 assert.equal(run(intra,{at:'14:33'}).slot.due,870);
 assert.equal(run(intra,{at:'14:35'}).slot.due,null);
});
test('CHOICEIN owner destination is the stock page',()=>{
 assert.equal(run(daily).link.url,'https://groww.in/stocks/choice-international-ltd');
});

test('a late, missing or failed current receipt cannot contradict the WAIT banner',()=>{
 for(const status of [undefined,'WAIT','late','publish error']){
  const r=run(intra,{at:'09:23',slots:{560:status}});
  assert.equal(r.scan.decision,'WAIT');
  assert.equal(r.scan.ready,false);
 }
 assert.equal(run(intra,{at:'09:23',slots:{560:'ok'}}).scan.decision,'BUY');
 const next={...intra,candle_end:time('09:25'),time_ist:time('09:26')};
 assert.equal(run(next,{at:'09:26',slots:{560:'late'}}).scan.decision,'BUY');
});
test('both dashboards reject expired bars, wrong phases and replayed or incomplete snapshots',()=>{
 for(const owner of [true,false]){
  assert.equal(run(intra,{at:'09:22',owner}).scan.live,true);
  assert.equal(run(intra,{at:'09:25',owner}).scan.decision,'WAIT');
  for(const extra of [{replay:true},{signals:[]},{candle_end:time('09:19')},
      {time_ist:time('09:19')},{time_ist:time('09:23')},{metrics:{phase:'EARLY',received:0}}]){
   assert.equal(run({...intra,...extra},{at:'09:22',owner}).scan.live,false);
  }
  const r={...intra,candle_end:time('10:00'),time_ist:time('10:01'),metrics:{phase:'OPENING_RANGE',received:270}};
  assert.equal(run(r,{at:'10:02',owner}).scan.live,true);
  assert.equal(run(r,{at:'10:06',owner}).scan.live,false);
  assert.equal(run({...r,metrics:{phase:'EARLY',received:60}},{at:'10:02',owner}).scan.live,false);
 }
});
test('browser alerts exclude old or unverified BUY signals and preserve warnings',()=>{
 const filter = new Function('currentModel','scans','events','timestamp','list',
    section('function notificationEvents(', 'const seen=new Set((()=>')+
    'return notificationEvents("intraday").map(e=>e.id);');
 const received=[
  {key:'BUY',at:time('09:21'),id:1,symbol:'TEST'},
  {key:'BUY',at:time('09:19'),id:2,symbol:'TEST'},
  {key:'BUY',at:time('09:21'),id:3,symbol:'OTHER'},
  {key:'DATA_WARNING',at:time('09:21'),id:4},
 ];
 const alerts=scan=>filter(()=>({}),()=>scan,()=>received,Date.parse,x=>x||[]);
 assert.deepEqual(alerts(run(intra,{at:'09:22'}).scan),[1,4]);
 assert.deepEqual(alerts(run(intra,{at:'09:23',slots:{560:'late'}}).scan),[4]);
 assert.deepEqual(alerts(run(intra,{at:'09:25',owner:false}).scan),[4]);
});

const checkSessions=new Function('model','v',
 section('const list=x=>','const plain=')+section('function ownerView(){','function drawOwnerReliability(')+
 'return ownerReadiness(v);');
const closeOfDay={day,m:1010};
function receipts(){
 const days={},model={events:[{type:'OWNER_AUDIT',days}],calendar_years:['2026'],holidays:{'2026-11-24':'Holiday'},
  delivery:{report_files:[]},report_files:[]};
 for(let i=0;i<40;i++){
  const d=new Date(Date.parse(day+'T00:00:00Z')-i*86400000).toISOString().slice(0,10);
  days[d]=Object.fromEntries(Array.from({length:63},(_,i)=>[560+5*i,'ok']));
  model.report_files.push('upstox_intraday_'+d+'.pdf');
  model.delivery.report_files.push('upstox_delivery_'+d+'.pdf');
 }
 return model;
}
test('20 consecutive regular NSE sessions require both private PDF receipts',()=>{
 const model=receipts(),r=checkSessions(model,closeOfDay);
 assert.equal(r.streak,20);
 assert.equal(r.rows.length,20);
 assert.equal(r.pending,null);
 assert.equal(r.rows.some(x=>['2026-11-24','2026-12-12','2026-12-13'].includes(x.day)),false);
 const file='upstox_delivery_2026-12-15.pdf';
 model.delivery.report_files=model.delivery.report_files.filter(n=>n!==file);
 model.delivery.report_files.push('upstox_backtest_delivery_2026-12-15.pdf');
 model.report_files.push(file);
 const bad=checkSessions(model,closeOfDay);
 assert.equal(bad.streak,1);
 assert.equal(bad.rows[1].delivery,false);
 assert.equal(bad.rows[1].ok,63);
});
test('unrecorded days and extra keys cannot fake a complete streak',()=>{
 const model=receipts(),days=model.events[0].days;
 delete days['2026-12-14'];
 assert.equal(checkSessions(model,closeOfDay).streak,2);
 delete days[day][565];
 Object.assign(days[day],{560:'WAIT',570:'late',575:'publish error',905:'ok',571:'ok',999:'ok'});
 const r=checkSessions(model,closeOfDay);
 assert.equal(r.streak,0);
 assert.deepEqual([r.rows[0].ok,r.rows[0].wait,r.rows[0].late,r.rows[0].missing],[59,1,1,2]);
});
test('pending and unknown sessions are never counted as completed',()=>{
 const model=receipts();
 const early=checkSessions(model,{day,m:565});
 assert.equal(early.pending.day,day);
 assert.equal(early.rows[0].day,'2026-12-15');
 model.report_files.shift();
 assert.equal(checkSessions(model,closeOfDay).pending.intraday,false);
 const next=checkSessions(model,{day:'2026-12-17',m:480});
 assert.equal(next.streak,0);
 assert.equal(next.rows[0].intraday,false);
 const unknown=checkSessions(model,{day:'2027-01-01',m:1020});
 assert.equal(unknown.unknown,true);
 assert.equal(unknown.streak,0);
 assert.deepEqual(unknown.rows,[]);
});
test('a partial day with both reports remains incomplete',()=>{
 const model=receipts();
 model.events[0].days[day]=Object.fromEntries(Array.from({length:44},(_,i)=>[655+i*5,i?'ok':'WAIT']));
 const r=checkSessions(model,closeOfDay);
 assert.equal(r.streak,0);
 assert.deepEqual([r.rows[0].ok,r.rows[0].wait,r.rows[0].missing],[43,1,19]);
 assert.equal(r.rows[0].verified,false);
});

