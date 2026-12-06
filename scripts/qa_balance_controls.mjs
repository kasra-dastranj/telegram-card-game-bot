// Local Flask/SQLite acceptance for Deck rules and the level reward/XP editor.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-balance-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',DB_PATH:path.join(root,`balance-${Date.now()}.db`),ARENA_ADMIN_TOKEN:'qa-balance-token'};env.DATABASE_PATH=env.DB_PATH;
for(const key of ['BOT_TOKEN','ADMIN_API_TOKEN','RUN_LIVE_TELEGRAM_TESTS'])delete env[key];
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os,sqlite3
from flask import jsonify
from core.database import DatabaseManager
from core.models import Card,CardRarity
from web.web_api import WebAPI
from systems.objectives import ObjectiveService
from systems.reward_ledger import apply_in
from systems.progression_config import config_in
from systems.deck_scoring import read
from systems.player_hub_system import PlayerHubSystem
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DB_PATH']);api=WebAPI(db)
with sqlite3.connect(db.db_path) as c:c.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
for user in (1,2):db.get_or_create_player(user,first_name='Test')
for key in ('a','b','c'):
    db.add_card(Card(key,key,CardRarity.NORMAL,5,5,5,5,[],card_type='POWER_TYPE'))
    for user in (1,2):db.add_card_to_player(user,key)
with sqlite3.connect(db.db_path) as c:c.execute('UPDATE player_progression SET level=10,total_xp=2700 WHERE user_id=1')
request=api.modes.create_invite(1,'deck','random')
@api.app.route('/qa/check',methods=['POST'])
def check():
    before=db.get_or_create_player(1).coins
    result=ObjectiveService(db).run(lambda c:apply_in(c,'qa-source-xp',2,'test','test',config_in(c)[0],xp=100))
    return jsonify(before=before,old_rules=read(db,request['request_id']),current_rules=read(db),result=result,profile=PlayerHubSystem(db).get_overview(2))
http=make_server('127.0.0.1',0,api.app);print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
let browser;const stderr=[];server.stderr.on('data',d=>stderr.push(d.toString()));
try{
 const port=await new Promise((resolve,reject)=>{let out='';const timer=setTimeout(()=>reject(Error('startup '+stderr.join(''))),30000);server.stdout.on('data',d=>{out+=d;const m=out.match(/READY:(\d+)/);if(m){clearTimeout(timer);resolve(Number(m[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('exit '+code+' '+stderr.join(''))));});
 const base=`http://127.0.0.1:${port}`;
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1100,height:950}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());
 async function login(){await page.locator('#token').fill('qa-balance-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});await page.waitForFunction(()=>!document.querySelector('#reload').disabled);}
 const input=p=>page.locator(`[data-path="${p}"]`);
 async function save(url){const response=page.waitForResponse(r=>r.url().endsWith(url)&&r.request().method()==='PUT');await page.locator('#save').click();assert.equal((await response).status(),200);await page.waitForFunction(()=>!document.querySelector('#reload').disabled);}
 await page.goto(base+'/mode-settings');await login();await page.locator('[data-mode="deck"]').click();
 await input('deck_scoring.round_win').fill('9');await input('deck_scoring.trait').fill('4');await save('/api/mode-settings');
 await page.screenshot({path:path.join(root,'deck-rules.png'),fullPage:true});
 await page.goto(base+'/achievements-admin');await login();await page.locator('#levelsTab').click();await page.locator('#levelSelect').waitFor();
 await input('levels.1.xp_next').fill('11');await input('levels.1.rewards.0.amount').fill('7');
 await page.locator('[data-action="add-reward"][data-path="levels.1.rewards"]').click();await page.locator('[data-kind="levels.1.rewards.4"]').selectOption('xp');await input('levels.1.rewards.4.amount').fill('30');
 await save('/api/level-program');await page.locator('#reload').click();await page.waitForFunction(()=>!document.querySelector('#reload').disabled);assert.equal(await input('levels.1.xp_next').inputValue(),'11');
 await page.setViewportSize({width:390,height:844});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.screenshot({path:path.join(root,'level-rewards-mobile.png'),fullPage:true});
 const result=await (await page.request.post(base+'/qa/check')).json();assert.equal(result.before,0);assert.equal(result.old_rules.round_win,5);assert.equal(result.current_rules.round_win,9);assert.equal(result.result.new_level,3);assert.equal(result.profile.level,3);assert.equal(result.profile.current_xp,19);
 await page.locator('[data-action="tab"][data-value="missions"]').click();await page.locator('[data-action="new"]').waitFor();
 assert.deepEqual(errors,[]);console.log('PASS: editable Deck rules and old-request isolation, achievement-level tab, reward/XP cost edit+reload, mobile layout, no retrospective payout, automatic bonus-XP cascade, profile curve and returning to achievement editor.');
}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
