// Offline browser acceptance: real Flask/SQLite and a manually ticked, mocked Telegram worker.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-broadcast-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',DB_PATH:path.join(root,`broadcast-${Date.now()}.db`),ARENA_ADMIN_TOKEN:'qa-broadcast-token',TELBATTLE_HELP_MEDIA_ROOT:path.join(root,'media')};env.DATABASE_PATH=env.DB_PATH;
for(const key of ['BOT_TOKEN','ADMIN_API_TOKEN','RUN_LIVE_TELEGRAM_TESTS'])delete env[key];
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os,asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from flask import jsonify
from PIL import Image
from core.database import DatabaseManager
from web.web_api import WebAPI
from bot.broadcast_delivery import deliver
from systems import broadcasts
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DB_PATH'])
for user in (101,102):db.get_or_create_player(user,first_name='Test '+str(user))
Image.new('RGB',(320,200),'navy').save(os.path.join(os.path.dirname(db.db_path),'sample.png'))
api=WebAPI(db);clock=[1000.0];broadcasts.time.time=lambda:clock[0];sent=[]
async def record(**kwargs):sent.append({'user':kwargs['chat_id'],'text':kwargs.get('text') or kwargs.get('caption')})
ctx=SimpleNamespace(bot_data={},bot=SimpleNamespace(send_message=AsyncMock(side_effect=record),send_photo=AsyncMock(side_effect=record),send_media_group=AsyncMock(side_effect=record)))
@api.app.route('/qa/tick',methods=['POST'])
def tick():
    clock[0]+=2;asyncio.run(deliver(SimpleNamespace(db=db),ctx));return jsonify(sent=sent)
@api.app.route('/qa/register',methods=['POST'])
def register():db.get_or_create_player(103,first_name='After start');return jsonify(ok=True)
http=make_server('127.0.0.1',0,api.app);print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
const stderr=[];server.stderr.on('data',data=>stderr.push(data.toString()));let browser;
try{
 const port=await new Promise((resolve,reject)=>{let out='';const timer=setTimeout(()=>reject(Error('Flask startup timeout')),30000);server.stdout.on('data',data=>{out+=data;const m=out.match(/READY:(\d+)/);if(m){clearTimeout(timer);resolve(Number(m[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('Flask exit '+code+' '+stderr.join(''))));});
 const base=`http://127.0.0.1:${port}`;
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1100,height:950}}),errors=[];
 page.on('pageerror',error=>errors.push(error.message));page.on('dialog',dialog=>dialog.accept());
 async function connect(){await page.locator('#token').fill('qa-broadcast-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});}
 async function control(id){const response=page.waitForResponse(r=>r.url().includes('/api/broadcasts')&&r.request().method()!=='GET');await page.locator('#'+id).click();assert.equal((await response).status(),200);await page.waitForFunction(()=>!document.querySelector('#refresh').disabled);}
 async function tick(){return (await page.request.post(base+'/qa/tick')).json();}
 async function refresh(){await page.locator('#refresh').click();await page.waitForFunction(()=>!document.querySelector('#refresh').disabled);}
 await page.goto(base+'/');await page.locator('a[href="broadcasts"]').click();await connect();
 await page.route('**/api/broadcasts',async route=>{if(route.request().method()==='POST'){await route.fetch();await route.abort('failed');}else await route.continue();},{times:1});
 await page.locator('#create').click();await page.locator('#retry').waitFor({state:'visible'});await page.waitForFunction(()=>!document.querySelector('#retry').disabled);
 await page.reload();await connect();await control('retry');assert.equal(await page.locator('#campaigns option').count(),1);
 await page.locator('#title').fill('اعلان نسخهٔ جدید');await page.locator('#body').fill('بازی برگشته! @TestAdmin\n<img src=x onerror=alert(1)>');
 await page.locator('#files').setInputFiles(path.join(root,'sample.png'));await page.locator('#photos img').waitFor();await page.waitForFunction(()=>!document.querySelector('#save').disabled);
 await control('save');assert.equal(await page.locator('#start').isDisabled(),true);
 await page.locator('#testUser').fill('101');await control('test');assert.equal((await tick()).sent.length,1);
 await refresh();assert.equal(await page.locator('#start').isDisabled(),false);assert.equal(await page.locator('#preview img').count(),0);
 await page.screenshot({path:path.join(root,'draft-desktop.png'),fullPage:true});
 await control('start');await page.request.post(base+'/qa/register');await control('pause');assert.equal((await tick()).sent.length,1);
 await control('resume');assert.equal((await tick()).sent.length,2);await refresh();await control('pause');
 assert.ok((await page.locator('#progress').innerText()).includes('ارسال‌شده: ۱'));assert.ok((await page.locator('#progress').innerText()).includes('مخاطبان: ۲'));
 await page.setViewportSize({width:390,height:844});await page.locator('#progress').scrollIntoViewIfNeeded();assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.screenshot({path:path.join(root,'paused-mobile.png'),fullPage:true});
 await control('cancel');assert.equal((await tick()).sent.length,2);await refresh();assert.ok((await page.locator('#progress').innerText()).includes('لغوشده: ۱'));
 const storage=await page.evaluate(()=>JSON.stringify({...sessionStorage,...localStorage}));assert.ok(!storage.includes('qa-broadcast-token'));assert.deepEqual(errors,[]);
 console.log('PASS: draft recovery after lost response, photo/text preview, successful test gate, explicit start, fixed recipients, pause/resume/cancel, mobile report and escaped text. All Telegram sends mocked.');
}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
