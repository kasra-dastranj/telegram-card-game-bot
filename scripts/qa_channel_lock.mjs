import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-channel-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',ARENA_ADMIN_TOKEN:'qa-channel-token',DATABASE_PATH:path.join(root,`channel-${Date.now()}.db`)};
delete env.BOT_TOKEN;delete env.ADMIN_API_TOKEN;delete env.RUN_LIVE_TELEGRAM_TESTS;
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os
from core.database import DatabaseManager
from web.web_api import WebAPI
from werkzeug.serving import make_server
api=WebAPI(DatabaseManager(os.environ['DATABASE_PATH']))
http=make_server('127.0.0.1',0,api.app,threaded=True)
print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
let browser;const stderr=[];server.stderr.on('data',d=>stderr.push(d.toString()));
try{
 const port=await new Promise((resolve,reject)=>{let output='';const timer=setTimeout(()=>reject(Error('startup '+stderr.join(''))),30000);server.stdout.on('data',d=>{output+=d;const found=output.match(/READY:(\d+)/);if(found){clearTimeout(timer);resolve(Number(found[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('exit '+code+' '+stderr.join(''))));});
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1100,height:950}}),errors=[];page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());
 const base=`http://127.0.0.1:${port}`;
 await page.goto(base+'/channel-lock');await page.locator('#token').fill('qa-channel-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});
 async function save(){const pending=page.waitForResponse(r=>r.url().endsWith('/api/channel-lock')&&r.request().method()==='PUT');await page.locator('#save').click();assert.equal((await pending).status(),200);await page.waitForFunction(()=>!document.querySelector('#save').disabled);}
 await page.locator('#channel').fill('@NewChannel');await page.locator('#text').fill('My message {channel} _ *');await save();assert.equal(await page.locator('#link').inputValue(),'https://t.me/NewChannel');assert.equal(await page.locator('#preview').innerText(),'My message @NewChannel _ *');
 await page.locator('#channel').fill('-1001234567890');await page.locator('#link').fill('https://t.me/+Private_123');await page.locator('#join_label').fill('Join now');await save();
 await page.locator('#enabled').uncheck();await save();await page.locator('#reload').click();await page.waitForFunction(()=>!document.querySelector('#reload').disabled);assert.ok(!await page.locator('#enabled').isChecked());
 assert.equal(await page.evaluate(()=>localStorage.length),0);assert.equal(await page.locator('#token').inputValue(),'');
 await page.setViewportSize({width:390,height:844});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.screenshot({path:path.join(root,'channel-lock-mobile.png'),fullPage:true});
 await page.locator('#logout').click();assert.ok(await page.locator('#workspace').isHidden());assert.deepEqual(errors,[]);
 console.log('PASS: real admin edits public/private channel, invite URL, text, buttons and enable switch; persistence, preview, mobile layout and memory-only token.');
}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
