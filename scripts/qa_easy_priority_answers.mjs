// Offline editor acceptance against real Flask/SQLite and synthetic characters.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-easy-priorities-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',TELBATTLE_OFFLINE_CI:'1',DB_PATH:path.join(root,`answers-${Date.now()}.db`),ARENA_ADMIN_TOKEN:'qa-easy-token'};
env.DATABASE_PATH=env.DB_PATH;
for(const key of ['BOT_TOKEN','ADMIN_API_TOKEN','RUN_LIVE_TELEGRAM_TESTS'])delete env[key];
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os
from core.database import DatabaseManager
from core.models import Card,CardRarity
from web.web_api import WebAPI
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DB_PATH'])
for i in range(12):db.add_card(Card('c'+str(i),['Jack Sparrow','Michael Scofield'][i] if i<2 else 'Test '+str(i),CardRarity.NORMAL,5,5,5,5,[]))
api=WebAPI(db)
http=make_server('127.0.0.1',0,api.app);print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
const stderr=[];server.stderr.on('data',data=>stderr.push(data.toString()));let browser;
try{
 const port=await new Promise((resolve,reject)=>{let out='';const timer=setTimeout(()=>reject(Error('Flask startup timeout')),30000);server.stdout.on('data',data=>{out+=data;const m=out.match(/READY:(\d+)/);if(m){clearTimeout(timer);resolve(Number(m[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('Flask exit '+code+' '+stderr.join(''))));});
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1100,height:950}}),errors=[];
 page.on('pageerror',error=>errors.push(error.message));page.on('dialog',dialog=>dialog.accept());
 await page.goto(`http://127.0.0.1:${port}/easy-questions`);await page.locator('#token').fill('qa-easy-token');
 async function load(){await page.locator('#load').click();await page.locator('#workspace').waitFor({state:'visible'});await page.waitForFunction(()=>!document.querySelector('#save').disabled);}
 async function add(id){await page.locator('#answerCard').selectOption(id);await page.locator('#addAnswer').click();}
 async function save(){const pending=page.waitForResponse(r=>r.url().endsWith('/api/easy/catalog')&&r.request().method()==='PUT');await page.locator('#save').click();const response=await pending;assert.equal(response.status(),200,JSON.stringify(await response.json()));await page.waitForFunction(()=>!document.querySelector('#save').disabled);return (await response.json()).catalog;}
 await load();await page.locator('#answerSearch').fill('Jack');assert.equal(await page.locator('#answerCard option').count(),1);
 await add('c0');await page.locator('#answerSearch').fill('');await add('c1');
 assert.match(await page.locator('#priorityAnswers li').first().textContent(),/Jack Sparrow/);
 await page.getByRole('button',{name:'بالاتر بردن 2',exact:true}).click();
 assert.match(await page.locator('#priorityAnswers li').first().textContent(),/Michael Scofield/);
 assert.deepEqual((await save()).questions[0].priority_cards,['c1','c0']);
 await page.locator('#questions button').nth(1).click();assert.equal(await page.locator('#priorityAnswers li').count(),0);
 await page.locator('#questions button').first().click();assert.equal(await page.locator('#priorityAnswers li').count(),2);
 await load();assert.match(await page.locator('#priorityAnswers li').first().textContent(),/Michael Scofield/);
 assert.equal(await page.locator('#answerCard option[value="c0"]').count(),0);
 for(let i=2;i<10;i++)await add('c'+i);
 assert.ok(await page.locator('#addAnswer').isDisabled());assert.equal((await save()).questions[0].priority_cards.length,10);
 await page.setViewportSize({width:390,height:844});
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1));
 await page.screenshot({path:path.join(root,'ten-answers-mobile.png'),fullPage:true});
 while(await page.locator('#priorityAnswers li').count())await page.getByRole('button',{name:'حذف پاسخ 1',exact:true}).click();
 assert.deepEqual((await save()).questions[0].priority_cards,[]);await load();assert.equal(await page.locator('#priorityAnswers li').count(),0);
 assert.deepEqual(errors,[]);console.log('Easy priority answers: search, add, reorder, question switching, save/reload, ten-card limit, mobile layout and optional empty list OK');
}finally{
 if(browser)await browser.close();server.kill();if(server.exitCode===null)await Promise.race([once(server,'exit'),new Promise(resolve=>setTimeout(resolve,3000))]);
}
