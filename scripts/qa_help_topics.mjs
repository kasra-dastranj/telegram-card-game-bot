import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-help-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',ARENA_ADMIN_TOKEN:'qa-help-token',DATABASE_PATH:path.join(root,`help-${Date.now()}.db`)};
delete env.BOT_TOKEN;delete env.ADMIN_API_TOKEN;delete env.RUN_LIVE_TELEGRAM_TESTS;
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os,sqlite3
from core.database import DatabaseManager
from systems.progression_config import config_in,save_config_in
from web.web_api import WebAPI
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DATABASE_PATH'])
with sqlite3.connect(db.db_path) as c:
 c.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
 cfg=config_in(c)[1];cfg['upgrade']={'epic':cfg['upgrade']['epic'],'legend':cfg['upgrade']['legend_A']}
 save_config_in(c,cfg,'synthetic-browser-qa')
api=WebAPI(db);http=make_server('127.0.0.1',0,api.app,threaded=True)
print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
let browser;const stderr=[];server.stderr.on('data',d=>stderr.push(d.toString()));
try{
 const port=await new Promise((resolve,reject)=>{let output='';const timer=setTimeout(()=>reject(Error('startup '+stderr.join(''))),30000);server.stdout.on('data',d=>{output+=d;const found=output.match(/READY:(\d+)/);if(found){clearTimeout(timer);resolve(Number(found[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('exit '+code+' '+stderr.join(''))));});
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1100,height:950}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());
 const base=`http://127.0.0.1:${port}`;
 await page.goto(base+'/learning');await page.locator('#token').fill('qa-help-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});
 await page.locator('#entryFilter').selectOption('guides');
 await page.locator('#entries button').filter({hasText:'ارتقای کارت'}).click();
 await page.waitForFunction(()=>document.querySelectorAll('#media img').length===2);
 assert.ok((await page.locator('#preview').innerText()).includes('200 XP'));
 assert.ok(!(await page.locator('#preview').innerText()).includes('{upgrade_rules}'));
 for(const mid of ['help-upgrade-epic','help-upgrade-legend']){
  const response=await page.request.get(base+'/api/learning/media/'+mid,{headers:{'X-Admin-Token':'qa-help-token'}});
  assert.equal(response.status(),200);fs.writeFileSync(path.join(root,mid+'.png'),await response.body());
 }
 async function save(){const pending=page.waitForResponse(r=>r.url().endsWith('/api/learning/catalog')&&r.request().method()==='PUT');await page.locator('#save').click();assert.equal((await pending).status(),200);await page.waitForFunction(()=>!document.querySelector('#save').disabled);}
 await save();await page.locator('#media .media-row').first().getByRole('button',{name:'حذف رسانه'}).click();await save();
 await page.locator('#reload').click();await page.waitForFunction(()=>!document.querySelector('#reload').disabled);await page.waitForFunction(()=>document.querySelectorAll('#media img').length===1);
 await page.setViewportSize({width:390,height:844});
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.screenshot({path:path.join(root,'help-editor-mobile.png'),fullPage:true});
 assert.deepEqual(errors,[]);
 console.log('PASS: new handbook topics, live upgrade rules and both PNG diagrams; editing/removal persistence and mobile admin layout.');
}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
