// Offline browser acceptance against real Flask/SQLite; no Telegram credentials.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-mode-settings-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',DB_PATH:path.join(root,`modes-${Date.now()}.db`),ARENA_ADMIN_TOKEN:'qa-mode-token',TELBATTLE_HELP_MEDIA_ROOT:path.join(root,'media')};env.DATABASE_PATH=env.DB_PATH;
for(const key of ['BOT_TOKEN','ADMIN_API_TOKEN','RUN_LIVE_TELEGRAM_TESTS'])delete env[key];
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os,sqlite3
from flask import jsonify
from core.database import DatabaseManager
from web.web_api import WebAPI
from systems import mode_settings
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DB_PATH']);api=WebAPI(db)
for user in (1,2):db.get_or_create_player(user,first_name='Test')
old=api.modes.create_invite(1,'quick','normal')['request_id']
@api.app.route('/qa/snapshots',methods=['POST'])
def snapshots():
    new=api.modes.create_invite(2,'quick','normal')['request_id']
    return jsonify(old=mode_settings.read(db,old,'quick'),new=mode_settings.read(db,new,'quick'))
@api.app.route('/qa/enable',methods=['POST'])
def enable():
    with sqlite3.connect(db.db_path) as conn:conn.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
    return jsonify(ok=True)
@api.app.route('/qa/heart-user',methods=['GET','POST'])
def heart_user():
    from flask import request
    if request.method=='POST':
        db.get_or_create_player(3,first_name='Permanent hearts')
        with sqlite3.connect(db.db_path) as c:
            c.execute('UPDATE progression_capacities SET purchased_hearts=5 WHERE user_id=3')
            c.execute('UPDATE players SET hearts=13,max_hearts=13 WHERE user_id=3')
    with sqlite3.connect(db.db_path) as c:
        row=c.execute('SELECT hearts,max_hearts FROM players WHERE user_id=3').fetchone()
        bonus=c.execute('SELECT purchased_hearts FROM progression_capacities WHERE user_id=3').fetchone()[0]
    return jsonify(hearts=row[0],max_hearts=row[1],permanent=bonus)
http=make_server('127.0.0.1',0,api.app);print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
const stderr=[];server.stderr.on('data',data=>stderr.push(data.toString()));let browser;
try{
 const port=await new Promise((resolve,reject)=>{let out='';const timer=setTimeout(()=>reject(Error('Flask startup timeout')),30000);server.stdout.on('data',data=>{out+=data;const m=out.match(/READY:(\d+)/);if(m){clearTimeout(timer);resolve(Number(m[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('Flask exit '+code+' '+stderr.join(''))));});
 const base=`http://127.0.0.1:${port}`;
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1100,height:950}}),errors=[];
 page.on('pageerror',error=>errors.push(error.message));page.on('dialog',dialog=>dialog.accept());
 const input=key=>page.locator(`[data-path="${key}"]`);
 async function idle(){await page.waitForFunction(()=>!document.querySelector('#reload').disabled);}
 async function connect(){await page.locator('#token').fill('qa-mode-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});await idle();}
 await page.goto(base+'/');await page.locator('a[href="mode-settings"]').click();await connect();
 assert.equal(await input('modes.quick.ability_seconds').inputValue(),'30');
 await page.locator('summary').click();assert.ok(await input('rewards.quick.win').isDisabled());
 await input('modes.quick.card_seconds').fill('95');await input('modes.quick.ability_seconds').fill('65');await input('modes.quick.page_size').fill('5');await input('modes.quick.visual_enabled').uncheck();
 await page.locator('[data-mode="easy"]').click();await page.locator('[data-round="1"]').uncheck();await input('modes.easy.choice_seconds').fill('75');
 assert.equal(await input('modes.easy.random_option_count').inputValue(),'5');await input('modes.easy.random_option_count').fill('20');
 await page.locator('[data-mode="quick"]').click();assert.equal(await input('modes.quick.card_seconds').inputValue(),'95');
 const response=page.waitForResponse(r=>r.url().endsWith('/api/mode-settings')&&r.request().method()==='PUT');await page.locator('#save').click();assert.equal((await response).status(),200);await idle();
 const snapshots=await (await page.request.post(base+'/qa/snapshots')).json();assert.equal(snapshots.old.card_seconds,60);assert.equal(snapshots.new.card_seconds,95);assert.equal(snapshots.new.visual_enabled,false);
 await page.reload();await connect();assert.equal(await input('modes.quick.card_seconds').inputValue(),'95');
 await page.screenshot({path:path.join(root,'quick-desktop.png'),fullPage:true});
 await page.request.post(base+'/qa/enable');await page.locator('#reload').click();await idle();await page.locator('summary').click();assert.ok(await input('rewards.quick.win').isEnabled());
 await page.request.post(base+'/qa/heart-user');await input('base_hearts').fill('20');
 const heartsSaved=page.waitForResponse(r=>r.url().endsWith('/api/mode-settings')&&r.request().method()==='PUT');await page.locator('#save').click();assert.equal((await heartsSaved).status(),200);await idle();
 assert.deepEqual(await (await page.request.get(base+'/qa/heart-user')).json(),{hearts:25,max_hearts:25,permanent:5});
 await input('modes.quick.card_seconds').fill('4');await page.locator('#save').click();await idle();assert.ok((await page.locator('#status').getAttribute('class')).includes('error'));
 await page.locator('#reload').click();await idle();assert.equal(await input('modes.quick.card_seconds').inputValue(),'95');
 await page.locator('[data-mode="easy"]').click();assert.ok(!await page.locator('[data-round="1"]').isChecked());
 assert.equal(await input('modes.easy.random_option_count').inputValue(),'20');await input('modes.easy.random_option_count').fill('3');
 const countSaved=page.waitForResponse(r=>r.url().endsWith('/api/mode-settings')&&r.request().method()==='PUT');await page.locator('#save').click();assert.equal((await countSaved).status(),200);await idle();
 await page.locator('#reload').click();await idle();assert.equal(await input('modes.easy.random_option_count').inputValue(),'3');
 await input('modes.easy.random_option_count').fill('0');const invalidCount=page.waitForResponse(r=>r.url().endsWith('/api/mode-settings')&&r.request().method()==='PUT');await page.locator('#save').click();assert.equal((await invalidCount).status(),400);await idle();
 assert.match(await page.locator('#status').textContent(),/تعداد کارت‌های تصادفی ایزی/);await page.locator('#reload').click();await idle();
 assert.equal(await input('base_hearts').inputValue(),'20');
 await page.setViewportSize({width:390,height:844});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.screenshot({path:path.join(root,'easy-mobile.png'),fullPage:true});
 const storage=await page.evaluate(()=>JSON.stringify({...sessionStorage,...localStorage}));assert.ok(!storage.includes('qa-mode-token'));assert.deepEqual(errors,[]);
 console.log('PASS: unchanged defaults, desktop/mobile controls, legacy reward lock, multi-tab persistence, validation, reload, token privacy and immutable old/new request snapshots.');
}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
