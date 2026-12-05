// Offline end-to-end: real admin, SQLite mission progress and built Mini App.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-mission-board-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',DB_PATH:path.join(root,`board-${Date.now()}.db`),ARENA_ADMIN_TOKEN:'qa-mission-token',TELBATTLE_HELP_MEDIA_ROOT:path.join(root,'media')};env.DATABASE_PATH=env.DB_PATH;
for(const key of ['BOT_TOKEN','ADMIN_API_TOKEN','RUN_LIVE_TELEGRAM_TESTS'])delete env[key];
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os,sqlite3
from pathlib import Path
from flask import jsonify,send_from_directory
from core.database import DatabaseManager
from core.models import Card,CardRarity
from web.web_api import WebAPI
from systems.objectives import emit_in
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DB_PATH']);db.get_or_create_player(1,first_name='Test')
db.add_card(Card('qa-hero','Test hero',CardRarity.NORMAL,5,5,5,5,[]));db.add_card_to_player(1,'qa-hero')
with sqlite3.connect(db.db_path) as c:c.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
api=WebAPI(db)
import web.miniapp_api as mini
mini.db=db;mini.app.config.update(TESTING=True,DEBUG=True)
@api.app.route('/qa/win',methods=['POST'])
def win():
    with sqlite3.connect(db.db_path) as c:emit_in(c,'qa-win',1,'match',{'result':'win'})
    return jsonify(ok=True)
@api.app.route('/miniapp-assets/')
def app_index():return send_from_directory(str(Path('frontend/game/dist').resolve()),'index.html')
@api.app.route('/miniapp-assets/<path:name>')
def app_file(name):return send_from_directory(str(Path('frontend/game/dist').resolve()),name)
def application(environ,start_response):
    return (mini.app if environ['PATH_INFO'].startswith('/api/v1/') else api.app)(environ,start_response)
http=make_server('127.0.0.1',0,application);print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
let browser;const stderr=[];server.stderr.on('data',data=>stderr.push(data.toString()));
try{
 const port=await new Promise((resolve,reject)=>{let out='';const timer=setTimeout(()=>reject(Error('startup timeout '+stderr.join(''))),30000);server.stdout.on('data',data=>{out+=data;const m=out.match(/READY:(\d+)/);if(m){clearTimeout(timer);resolve(Number(m[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('server exit '+code+' '+stderr.join(''))));});
 const base=`http://127.0.0.1:${port}`;
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1100,height:950}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());
 await page.route('https://**',route=>route.abort());
 const input=path=>page.locator(`[data-path="${path}"]`);
 async function save(){const response=page.waitForResponse(r=>r.url().endsWith('/api/mission-admin')&&r.request().method()==='PUT');await page.locator('#save').click();assert.equal((await response).status(),200);await page.waitForFunction(()=>!document.querySelector('#reload').disabled);}
 await page.goto(base+'/');await page.locator('a[href="missions-admin"]').click();
 await page.locator('#token').fill('bad');await page.locator('#connect').click();await page.waitForFunction(()=>!document.querySelector('#token').disabled);
 await page.locator('#token').fill('qa-mission-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});
 await page.locator('[data-action="new"]').click();await input('missions.0.definition.title').fill('پیروزی آزمایشی');
 await input('missions.0.definition.repeat.kind').selectOption('days');await input('missions.0.definition.repeat.days').fill('10');await input('missions.0.definition.goals.0.target').fill('1');
 await page.locator('[data-kind="missions.0.definition.rewards.1"]').selectOption('free_silver_claim');await input('missions.0.definition.rewards.1.amount').fill('1');
 await save();const publish=page.waitForResponse(r=>r.url().endsWith('/api/mission-admin')&&r.request().method()==='POST');await page.locator('[data-action="publish"]').click();assert.equal((await publish).status(),200);await page.waitForFunction(()=>!document.querySelector('#reload').disabled);
 assert.ok(await input('missions.0.definition.goals.0.target').isDisabled());
 await page.screenshot({path:path.join(root,'published-desktop.png'),fullPage:true});
 await page.locator('[data-action="tab"][data-value="daily"]').click();await input('daily.enabled').check();await input('daily.length').fill('360');await page.locator('#specialDay').fill('10');await page.locator('[data-action="add-day"]').click();
 await page.locator('[data-kind="daily.overrides.10.0"]').selectOption('free_silver_claim');await input('daily.overrides.10.0.amount').fill('1');await save();
 await page.setViewportSize({width:390,height:844});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.screenshot({path:path.join(root,'daily-mobile.png'),fullPage:true});
 const catalog=(await (await page.request.get(base+'/api/mission-admin',{headers:{'X-Admin-Token':'qa-mission-token'}})).json()).catalog;assert.equal(catalog.daily.length,360);assert.equal(catalog.missions[0].definition.repeat.days,10);
 await page.request.post(base+'/qa/win');const key='obj:'+catalog.missions[0].id;
 const player=await browser.newPage({viewport:{width:430,height:900}});player.on('pageerror',e=>errors.push(e.message));await player.route('https://**',route=>route.abort());
 await player.goto(base+'/miniapp-assets/');await player.locator('[data-action="onboarding-skip"]').click();await player.locator('[data-action="hub-progress"]').first().click();
 await player.locator(`[data-action="claim-mission"][data-id="${key}"]`).click();await player.locator('[role="status"] img').waitFor();
 assert.ok((await player.locator('[role="status"]').filter({has:player.locator('img')}).innerText()).includes('سیلور کلیم'));
 await player.screenshot({path:path.join(root,'player-reward-mobile.png'),fullPage:true});
 assert.equal(await player.locator(`[data-action="claim-mission"][data-id="${key}"]`).count(),0);
 await player.locator('[data-action="claim-mission"][data-id="objdaily:main"]').click();await player.waitForFunction(()=>!document.querySelector('[data-action="claim-mission"][data-id="objdaily:main"]'));
 assert.deepEqual(errors,[]);assert.ok(!(await page.evaluate(()=>JSON.stringify({...localStorage,...sessionStorage}))).includes('qa-mission-token'));
 console.log('PASS: authentication retry, mission draft/save/publication, immutable rules, 10-day period, 360-day calendar and day override, desktop/mobile layout, real Mini App manual claim, stored Silver Claim artwork and daily claim.');
}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
