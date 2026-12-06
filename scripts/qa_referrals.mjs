// Real local admin publication, with synthetic friends/tutorial completions only.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-referrals-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',ARENA_ADMIN_TOKEN:'qa-referral-token',DATABASE_PATH:path.join(root,`refs-${Date.now()}.db`)};
delete env.BOT_TOKEN;delete env.ADMIN_API_TOKEN;delete env.RUN_LIVE_TELEGRAM_TESTS;
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os,sqlite3
from flask import request,jsonify
from core.database import DatabaseManager
from web.web_api import WebAPI
from systems import referrals as r,learning
from systems.achievements import Achievements
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DATABASE_PATH']);api=WebAPI(db)
with sqlite3.connect(db.db_path) as c:c.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
for user in (1,2,3):db.get_or_create_player(user,first_name='Test')
code='ref_'+r.overview(db,1)['code']
r.start(db,2,code)
@api.app.route('/qa/complete',methods=['POST'])
def complete():
    value=learning.begin(db,2);learning.move(db,2,value['token'],'claim','complete',status='completed')
    r.start(db,3,code)
    return jsonify(r.overview(db,1))
@api.app.route('/qa/settle',methods=['POST'])
def settle():
    r.settle_pending(db);return jsonify(r.overview(db,1))
@api.app.route('/qa/achievement',methods=['GET','POST'])
def achievement():
    board=Achievements(db)
    if request.method=='POST':board.claim(1,request.get_json()['id'])
    with sqlite3.connect(db.db_path) as c:
        claims=c.execute("SELECT quantity FROM player_economy_items WHERE user_id=1 AND item='free_silver_claim'").fetchone()[0]
    return jsonify(board=board.list(1),claims=claims,coins=db.get_or_create_player(1).coins)
http=make_server('127.0.0.1',0,api.app);print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
let browser;const stderr=[];server.stderr.on('data',d=>stderr.push(d.toString()));
try{
 const port=await new Promise((resolve,reject)=>{let output='';const timer=setTimeout(()=>reject(Error('startup '+stderr.join(''))),30000);server.stdout.on('data',d=>{output+=d;const found=output.match(/READY:(\d+)/);if(found){clearTimeout(timer);resolve(Number(found[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('exit '+code+' '+stderr.join(''))));});
 const base=`http://127.0.0.1:${port}`;
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1100,height:950}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());
 async function login(){await page.locator('#token').fill('qa-referral-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});await page.waitForFunction(()=>!document.querySelector('#reload').disabled);}
 async function save(url){const response=page.waitForResponse(r=>r.url().endsWith(url)&&r.request().method()==='PUT');await page.locator('#save').click();assert.equal((await response).status(),200);await page.waitForFunction(()=>!document.querySelector('#reload').disabled);}
 await page.goto(base+'/referrals-admin');await login();await page.locator('#text').fill('Custom invitation text');await page.locator('#enabled').uncheck();await save('/api/referrals-admin');
 assert.equal((await (await page.request.post(base+'/qa/complete')).json()).paid,0);
 await page.locator('#enabled').check();await save('/api/referrals-admin');assert.equal((await (await page.request.post(base+'/qa/settle')).json()).paid,1);
 await page.locator('#reload').click();await page.waitForFunction(()=>!document.querySelector('#reload').disabled);assert.equal(await page.locator('#text').inputValue(),'Custom invitation text');
 await page.screenshot({path:path.join(root,'referrals-admin.png'),fullPage:true});
 await page.goto(base+'/achievements-admin');await login();await page.locator('[data-action="new"]').click();
 const input=p=>page.locator(`[data-path="${p}"]`);
 await input('missions.0.definition.title').fill('Invite a friend');await input('missions.0.definition.goals.0.event').selectOption('referral');
 assert.equal(await page.locator('[data-filter]').count(),0);assert.equal(await input('missions.0.definition.goals.0.count').count(),0);
 await input('missions.0.definition.goals.0.target').fill('1');await input('missions.0.definition.rewards.1.amount').fill('9');await save('/api/achievement-admin');
 const publication=page.waitForResponse(r=>r.url().endsWith('/api/achievement-admin')&&r.request().method()==='POST');await page.locator('[data-action="publish"]').click();assert.equal((await publication).status(),200);await page.waitForFunction(()=>!document.querySelector('#reload').disabled);
 let result=await (await page.request.get(base+'/qa/achievement')).json();const item=result.board.achievements[0];assert.ok(item.completed&&item.can_claim);assert.equal(item.goals[0].current,1);assert.equal(result.claims,1);assert.equal(result.coins,0);
 result=await (await page.request.post(base+'/qa/achievement',{data:{id:item.id}})).json();assert.equal(result.coins,9);assert.equal(result.claims,1);assert.ok(result.board.achievements[0].owned);
 await page.setViewportSize({width:390,height:844});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.screenshot({path:path.join(root,'referral-achievement-mobile.png'),fullPage:true});
 assert.deepEqual(errors,[]);console.log('PASS: invite text/switch edit+reload, pause/new-user exclusion/pending completion recovery, real achievement event picker clears match filters, lifetime progress before badge publication, separate manual medal/prize claim, fixed Silver inventory and mobile layout.');
}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
