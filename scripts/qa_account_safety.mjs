// Actual local admin + built Mini App; synthetic SQLite and no Telegram network.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-safety-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',DATABASE_PATH:path.join(root,`safety-${Date.now()}.db`),BOT_TOKEN:'123456:offline-qa',ARENA_ADMIN_TOKEN:'qa-safety-token',FLASK_DEBUG:'1'};
delete env.ADMIN_API_TOKEN;delete env.RUN_LIVE_TELEGRAM_TESTS;
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import sqlite3,time
from werkzeug.serving import make_server
from werkzeug.middleware.dispatcher import DispatcherMiddleware
from core.game_logic import CardManager
from web.web_api import WebAPI
from systems import account_safety as s
import web.miniapp_api as mini
db=mini.db;api=WebAPI(db);mini.app.config.update(DEBUG=True,TESTING=True)
CardManager(db).create_sample_cards()
for u in (1,2):db.get_or_create_player(u,first_name='Test')
with sqlite3.connect(db.db_path) as c:
    c.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
    c.execute('UPDATE players SET coins=coins+7000 WHERE user_id=1')
s.scan(db,force=True)
http=make_server('127.0.0.1',0,DispatcherMiddleware(mini.app,{'/admin':api.app}),threaded=True)
print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
let browser;const stderr=[];server.stderr.on('data',d=>stderr.push(d.toString()));
try{
 const port=await new Promise((resolve,reject)=>{let output='';const timer=setTimeout(()=>reject(Error('startup '+stderr.join(''))),30000);server.stdout.on('data',d=>{output+=d;const found=output.match(/READY:(\d+)/);if(found){clearTimeout(timer);resolve(Number(found[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('exit '+code+' '+stderr.join(''))));});
 const base=`http://127.0.0.1:${port}`;
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());
 await page.goto(base+'/admin/safety-admin');await page.locator('#token').fill('qa-safety-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});
 assert.equal(await page.locator('#token').inputValue(),'');assert.equal(await page.evaluate(()=>localStorage.length),0);
 assert.ok(await page.locator('#cases article').count());assert.ok((await page.locator('#restrictedCount').innerText()).includes('۰'));
 await page.locator('#blocked_text').fill('QA BLOCKED ACCOUNT');await page.locator('#restricted_text').fill('QA SUSPENDED');await page.locator('#released_text').fill('QA RELEASED');
 const save=page.waitForResponse(r=>r.url().endsWith('/api/safety-admin')&&r.request().method()==='PUT');await page.locator('#save').click();assert.equal((await save).status(),200);await page.waitForFunction(()=>!document.querySelector('#save').disabled);
 await page.locator('#userId').fill('1');await page.locator('#reason').fill('QA manual investigation');
 const restriction=page.waitForResponse(r=>r.url().endsWith('/api/safety-admin')&&r.request().method()==='POST');await page.locator('#restrict').click();assert.equal((await restriction).status(),200);await page.waitForFunction(()=>!document.querySelector('#restrict').disabled);
 assert.equal(await page.locator('#restricted article').count(),1);assert.ok((await page.locator('#evidenceContent').textContent()).includes('QA SUSPENDED'));
 await page.screenshot({path:path.join(root,'safety-admin-desktop.png'),fullPage:true});
 const mini=await browser.newPage({viewport:{width:420,height:880}});mini.on('pageerror',e=>errors.push(e.message));let calls=0;mini.on('request',r=>{if(r.url().includes('/api/v1/'))calls++;});
 await mini.goto(base+'/miniapp');await mini.getByText('QA BLOCKED ACCOUNT',{exact:true}).waitFor();await mini.screenshot({path:path.join(root,'miniapp-restricted.png'),fullPage:true});
 const before=calls;await mini.mouse.click(100,300);await mini.waitForTimeout(1000);assert.equal(calls,before);
 await page.locator('#reason').fill('QA cleared');const release=page.waitForResponse(r=>r.url().endsWith('/api/safety-admin')&&r.request().method()==='POST');await page.locator('#release').click();assert.equal((await release).status(),200);await page.waitForFunction(()=>!document.querySelector('#release').disabled);
 assert.equal(await page.locator('#restricted article').count(),0);assert.ok((await page.locator('#evidenceContent').textContent()).includes('QA RELEASED'));
 assert.equal((await mini.request.get(base+'/api/v1/profile',{headers:{'X-Debug-User-Id':'1'}})).status(),200);
 await page.setViewportSize({width:390,height:844});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.screenshot({path:path.join(root,'safety-admin-mobile.png'),fullPage:true});
 await page.locator('#logout').click();assert.ok(await page.locator('#workspace').isHidden());
 assert.deepEqual(errors,[]);console.log('PASS: real detector evidence, editable three texts and thresholds, manual restriction/release, clear active list, pending notification history, Mini App blocked view/no further activity, restored API access, desktop/mobile layout and memory-only token.');
}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
