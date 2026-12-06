const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const {createServer} = require('node:http');
const {chromium} = require('playwright');
const {resolve} = require('node:path');
const root = resolve(__dirname,'../../frontend');
const executablePath = process.env.RELAY_PILOT_CHROMIUM || undefined;
const screenshots = process.env.RELAY_PILOT_SCREENSHOTS;
const allowed = new Set(['hosted-chat-pilot.js','hosted-chat-pilot-state.js','dom.js','style.css','chat.css','shell.css']);
const pageCode = String.raw`<!doctype html><html lang="he" dir="rtl"><meta name="viewport" content="width=device-width">
<link rel="stylesheet" href="/style.css"><link rel="stylesheet" href="/chat.css"><main id="fixture"></main>
<script type="module">
import {hostedChatPilot} from './hosted-chat-pilot.js';
const model = 'sha256:'+'a'.repeat(64), worker = 'fixture-mac';
const control = new AbortController();
window.requests=[];
let failure=true;
const pilots={
 t:(en,he)=>he, project:'isolated-demo', isolatedProject:'isolated-demo', admin:false, canSubmit:true, signal:control.signal, pollDelay:20,pollLimit:2,
 workers:[{id:worker,active:true,available:true,kinds:['prompt'],models:[{name:'Fixture model',digest:model}]},{id:'learning-only',active:true,available:true,kinds:['learning'],models:[{name:'No',digest:model}]}],
 call:async (url,method,body)=>{
  window.requests.push({url,method,body});
  if(method==='POST'){
   if(failure){failure=false;throw Error('synthetic lost response')}
   return {id:body.request_key};
  }
  const posted=window.requests.filter(x=>x.method==='POST').at(-1);
  return {id:posted.body.request_key,owned:true,worker_id:worker,status:'succeeded',
   result:{answer:'<em>דנה</em>',model_digest:model}};
 }
};
window.stopPilot=()=>control.abort();
window.tryDenied=()=>hostedChatPilot({...pilots,project:'default'});
window.showOffline=()=>document.querySelector('main').append(hostedChatPilot({...pilots,workers:[]}));
document.querySelector('main').append(hostedChatPilot(pilots));
</script>`;
(async()=>{
 const server=createServer(async (q,s)=>{const key=q.url.slice(1);if(!key){s.setHeader('Content-Type','text/html;charset=utf-8');s.end(pageCode);return}
 if(!allowed.has(key)){s.writeHead(404).end();return}
 s.setHeader('Content-Type',key.endsWith('.js')?'text/javascript; charset=utf-8':'text/css; charset=utf-8');s.end(await fs.readFile(root+'/'+key));
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 const url='http://127.0.0.1:'+server.address().port+'/';
 const browser=await chromium.launch({executablePath});
 try{
 const page=await browser.newPage({viewport:{width:390,height:844}});page.setDefaultTimeout(7000);await page.goto(url);
 const panel=page.getByRole('region',{name:'פיילוט שיחה משותפת'});await panel.waitFor();
 assert.equal(await page.evaluate(()=>window.tryDenied()),null);
 assert.equal(await page.getByRole('option',{name:'learning-only'}).count(),0);
 await panel.getByLabel('מחשב לביצוע').selectOption('fixture-mac');
 await panel.getByLabel('מודל',{exact:true}).selectOption({label:'Fixture model'});
 await panel.getByLabel('הודעת בדיקה',{exact:true}).fill('קוראים לי דנה');
 assert.equal(await panel.getByRole('button',{name:'שליחת הודעת בדיקה'}).isEnabled(),false);
 await panel.getByRole('checkbox').check();
 await panel.getByRole('button',{name:'שליחת הודעת בדיקה'}).click();
 await panel.getByRole('button',{name:'ניסיון חוזר לאותה בקשה'}).click();
 await panel.getByText('<em>דנה</em>',{exact:true}).waitFor();
 assert.equal(await panel.locator('em').count(),0);
 const sent=await page.evaluate(()=>window.requests.filter(x=>x.method==='POST'));
 assert.deepEqual(sent[0],sent[1]);
 assert.ok(sent[0].url.startsWith('cluster/member/projects/isolated-demo/'));
 await panel.getByLabel('הודעת בדיקה',{exact:true}).fill('איך קוראים לי?');
 await panel.getByRole('checkbox').check();
 await panel.getByRole('button',{name:'שליחת הודעת בדיקה'}).click();
 await panel.getByText('התקבלה תשובה.',{exact:true}).waitFor();
 const turns=await page.evaluate(()=>window.requests.filter(x=>x.method==='POST'));
 assert.deepEqual(turns[2].body.dependencies,[turns[0].body.request_key]);
 assert.deepEqual(turns[2].body.payload,{prompt:'איך קוראים לי?',include_dependencies:true});
 assert.notEqual(turns[2].body.request_key,turns[0].body.request_key);
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
 await page.evaluate(()=>window.scrollTo(0,0));
 if (screenshots) await page.screenshot({path:resolve(screenshots,'hosted-chat-mobile.png')});
 await page.setViewportSize({width:1280,height:884});
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),true);
 if (screenshots) await page.screenshot({path:resolve(screenshots,'hosted-chat-desktop.png')});
 await page.evaluate(()=>window.stopPilot());assert.equal(await panel.locator('li').count(),0);
 await page.reload(); const newPanel=page.getByRole('region',{name:'פיילוט שיחה משותפת'});await newPanel.waitFor();
 assert.equal(await newPanel.locator('li').count(),0);
 await page.evaluate(()=>window.showOffline());
 await page.getByText('אין מחשב זמין בפרויקט הזה.',{exact:true}).waitFor();
 console.log('PASS: Hebrew/mobile and desktop; isolated-project and worker guard, consent, stable retry, bounded follow-up, literal result, abort, refresh, offline');
 } finally {await browser.close();server.close();}
})().catch(err=>{console.error(err);process.exitCode=1;});
