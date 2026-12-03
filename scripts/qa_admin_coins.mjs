// Offline acceptance: real admin API + disposable SQLite, no Telegram requests.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';

const root=path.resolve('.test-tmp-admin-coins-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',DB_PATH:path.join(root,`browser-${Date.now()}.db`),ARENA_ADMIN_TOKEN:'qa-coins-token',ARENA_ADMIN_ACTOR:'qa-operator'};
env.DATABASE_PATH=env.DB_PATH;
for(const key of ['BOT_TOKEN','ADMIN_API_TOKEN','ARENA_ADMIN_WRITE_ACTOR','RUN_LIVE_TELEGRAM_TESTS'])delete env[key];
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os
from core.database import DatabaseManager
from web.web_api import WebAPI
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DB_PATH'])
for user in (101,102):
    db.get_or_create_player(user,first_name='بازیکن '+str(user),username='player'+str(user))
    db.add_coins(user,100)
http=make_server('127.0.0.1',0,WebAPI(db).app)
print('READY:'+str(http.server_port),flush=True)
http.serve_forever()
`],{env,windowsHide:true});
const stderr=[];server.stderr.on('data',data=>stderr.push(data.toString()));let browser;
try{
 const port=await new Promise((resolve,reject)=>{
  let out='';const timer=setTimeout(()=>reject(Error('Flask startup timeout')),30000);
  server.stdout.on('data',data=>{out+=data;const match=out.match(/READY:(\d+)/);if(match){clearTimeout(timer);resolve(Number(match[1]));}});
  server.once('error',reject);server.once('exit',code=>reject(Error('Flask exited '+code+' '+stderr.join(''))));
 });
 const base=`http://127.0.0.1:${port}`;
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1100,height:950}}),errors=[],requests=[];
 page.on('pageerror',error=>errors.push(error.message));
 let approve=false;page.on('dialog',dialog=>approve?dialog.accept():dialog.dismiss());
 page.on('request',req=>{if(req.url().endsWith('/api/admin-coins/grant'))requests.push(req.postDataJSON());});
 async function data(endpoint){const r=await page.request.get(base+'/api/admin-coins/'+endpoint,{headers:{'X-Admin-Token':'qa-coins-token'}});assert.equal(r.status(),200);return r.json();}
 async function connect(){await page.locator('#token').fill('qa-coins-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});}
 async function lookup(value){await page.locator('#userId').fill(value);const response=page.waitForResponse(r=>r.url().includes('/api/admin-coins/player?'));await page.locator('#lookup').click();await response;await page.waitForFunction(()=>!document.querySelector('#lookup').disabled);}

 await page.goto(base+'/');await page.locator('a[href="admin-coins"]').click();
 await page.locator('#token').fill('invalid');await page.locator('#connect').click();await page.getByText('توکن مدیریت معتبر لازم است.').waitFor();
 await connect();await lookup('۱۰۱');assert.ok((await page.locator('#recipient').innerText()).includes('player101'));
 await page.locator('#amount').fill('0');await page.locator('#grant').click();assert.equal(requests.length,0);
 await page.locator('#amount').fill('۵۰۰');await page.locator('#reason').fill('سفارش <img src=x onerror=alert(1)>');
 await page.locator('#grant').click();assert.equal(requests.length,0); // Cancelled review is read-only.
 assert.equal((await data('player?user_id=101')).player.coins,100);

 approve=true;
 // Commit on the server, then lose the response to exercise the real retry flow.
 await page.route('**/api/admin-coins/grant',async route=>{await route.fetch();await route.abort('failed');},{times:1});
 await page.locator('#grant').click();await page.locator('#pendingHint').waitFor({state:'visible'});
 await page.waitForFunction(()=>!document.querySelector('#grant').disabled);
 assert.equal((await data('player?user_id=101')).player.coins,600);
 assert.equal(await page.locator('#amount').isDisabled(),true);
 const originalKey=requests[0].request_key;
 await page.reload();await connect();
 assert.equal(await page.locator('#token').inputValue(),'');
 const replay=page.waitForResponse(r=>r.url().endsWith('/api/admin-coins/grant'));
 await page.locator('#grant').click();assert.equal((await (await replay).json()).replayed,true);
 await page.locator('#receipt').waitFor({state:'visible'});
 await page.waitForFunction(()=>document.querySelectorAll('.entry').length===1);
 assert.equal(requests[1].request_key,originalKey);assert.equal(requests.length,2);
 assert.equal((await data('player?user_id=101')).player.coins,600);
 assert.equal(await page.locator('#grant').isDisabled(),true);
 assert.ok((await page.locator('#history').innerText()).includes('<img src=x onerror=alert(1)>'));
 assert.equal(await page.locator('#history img').count(),0);
 const storage=await page.evaluate(()=>JSON.stringify({...sessionStorage,...localStorage}));assert.ok(!storage.includes('qa-coins-token'));
 await page.screenshot({path:path.join(root,'credit-desktop.png'),fullPage:true});

 await page.locator('#newGrant').click();await lookup('999');
 assert.equal(await page.locator('#grant').isDisabled(),true);
 await lookup('101');await page.locator('#userId').fill('102');assert.equal(await page.locator('#grant').isDisabled(),true);
 await lookup('102');await page.locator('#amount').fill('۲۵');
 const second=page.waitForResponse(r=>r.url().endsWith('/api/admin-coins/grant'));
 await page.locator('#grant').click();assert.equal((await second).status(),200);
 await page.waitForFunction(()=>document.querySelectorAll('.entry').length===2);
 assert.notEqual(requests[2].request_key,originalKey);
 assert.equal((await data('player?user_id=102')).player.coins,125);
 await page.locator('#playerHistory').click();await page.waitForFunction(()=>document.querySelectorAll('.entry').length===1);
 assert.ok((await page.locator('#historyScope').innerText()).includes('102'));
 await page.locator('#allHistory').click();await page.waitForFunction(()=>document.querySelectorAll('.entry').length===2);
 await page.setViewportSize({width:390,height:844});await page.locator('#receipt').scrollIntoViewIfNeeded();
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.screenshot({path:path.join(root,'credit-mobile.png'),fullPage:true});
 await page.locator('#disconnect').click();await page.locator('#workspace').waitFor({state:'hidden'});
 await connect();assert.equal(await page.locator('#grant').isDisabled(),true); // Completed draft survives reconnect.
 assert.deepEqual(errors,[]);
 console.log('PASS: authenticated admin panel, Persian numbers, review cancellation, response-loss recovery after reload, stable request ID, exact balances, safe history, mobile layout.');
}finally{
 if(browser)await browser.close();
 if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}
}
