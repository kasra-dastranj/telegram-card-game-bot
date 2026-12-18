// Real offline admin pages against temporary SQLite, with Python 3.9 date parsing.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-mission-validation-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',TELBATTLE_OFFLINE_CI:'1',DB_PATH:path.join(root,`missions-${Date.now()}.db`),ARENA_ADMIN_TOKEN:'qa-mission-token'};
env.DATABASE_PATH=env.DB_PATH;
for(const key of ['BOT_TOKEN','ADMIN_API_TOKEN','RUN_LIVE_TELEGRAM_TESTS'])delete env[key];
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os
from datetime import datetime
from core.database import DatabaseManager
from web.web_api import WebAPI
from systems import objectives
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DB_PATH']);api=WebAPI(db)
class Python39DateTime(datetime):
    @classmethod
    def fromisoformat(cls,value):
        if value.endswith('Z'):raise ValueError('Python 3.9 rejects Z')
        return super().fromisoformat(value)
objectives.datetime=Python39DateTime
http=make_server('127.0.0.1',0,api.app);print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
const stderr=[];server.stderr.on('data',data=>stderr.push(data.toString()));let browser;
try{
 const port=await new Promise((resolve,reject)=>{let out='';const timer=setTimeout(()=>reject(Error('Flask startup timeout')),30000);server.stdout.on('data',data=>{out+=data;const m=out.match(/READY:(\d+)/);if(m){clearTimeout(timer);resolve(Number(m[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('Flask exit '+code+' '+stderr.join(''))));});
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1100,height:950}}),errors=[];
 page.on('pageerror',error=>errors.push(error.message));page.on('dialog',dialog=>dialog.accept());
 const input=key=>page.locator(`[data-path="missions.0.definition.${key}"]`);
 for(const kind of ['mission','achievement']){
  const endpoint=`/api/${kind}-admin`;
  await page.goto(`http://127.0.0.1:${port}/${kind==='mission'?'missions':'achievements'}-admin`);
  await page.locator('#token').fill('qa-mission-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});
  await page.locator('[data-action="new"]').click();await input('title').fill(`QA ${kind}`);
  async function save(status){const result=page.waitForResponse(r=>r.url().endsWith(endpoint)&&r.request().method()==='PUT');await page.locator('#save').click();const response=await result;assert.equal(response.status(),status,JSON.stringify(await response.json()));await page.waitForFunction(()=>!document.querySelector('#reload').disabled);return response;}
  // The untouched default draft already contains toISOString() timestamps.
  await save(200);
  await input('goals.0.target').fill('0');await save(400);
  assert.match(await page.locator('#status').textContent(),/تعداد هدف/);
  await page.screenshot({path:path.join(root,`${kind}-target-error.png`),fullPage:true});
  await input('goals.0.target').fill('3');
  await page.locator('[data-filter-select]').selectOption('mode');await save(400);
  assert.match(await page.locator('#status').textContent(),/شرط هدف نباید خالی/);
  await page.locator('[data-filter$=".mode"]').fill('quick');
  if(kind==='mission'){
   await page.locator('[data-time$=".start"]').fill('2026-12-18T12:00');
   await page.locator('[data-time$=".end"]').fill('2026-12-25T12:00:30');
   await input('repeat.kind').selectOption('days');await input('repeat.days').fill('10');
  }
  const response=await save(200),catalog=(await response.json()).catalog;
  if(kind==='mission'){
   assert.equal(catalog.missions[0].definition.start,'2026-12-18T08:30:00.000Z');
   assert.equal(catalog.missions[0].definition.end,'2026-12-25T08:30:30.000Z');
   assert.equal(catalog.missions[0].definition.repeat.days,10);
  }
  const published=page.waitForResponse(r=>r.url().endsWith(endpoint)&&r.request().method()==='POST');await page.locator('[data-action="publish"]').click();assert.equal((await published).status(),200);
  await page.waitForFunction(()=>!document.querySelector('#reload').disabled);await page.locator('#reload').click();await page.waitForFunction(()=>!document.querySelector('#reload').disabled);
  assert.equal(await input('title').inputValue(),`QA ${kind}`);
 }
 assert.deepEqual(errors,[]);console.log('Mission and achievement admin: default Z dates, zero rewards, field-specific errors, Tehran times with seconds, save/publish/reload OK');
}finally{
 if(browser)await browser.close();server.kill();if(server.exitCode===null)await Promise.race([once(server,'exit'),new Promise(resolve=>setTimeout(resolve,3000))]);
}
