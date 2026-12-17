import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-arena-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',ARENA_ADMIN_TOKEN:'qa-arena-token',DATABASE_PATH:path.join(root,`arena-${Date.now()}.db`)};
delete env.BOT_TOKEN;delete env.ADMIN_API_TOKEN;delete env.RUN_LIVE_TELEGRAM_TESTS;
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os
from core.database import DatabaseManager
from core.models import Card,CardRarity
from systems.game_mode_system import GameModeSystem
from systems.arena_registry import ArenaRegistry
from web.web_api import WebAPI
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DATABASE_PATH']);modes=GameModeSystem(db)
for cid,name in [('subzero','Sub Zero'),('scorpion','Scorpion'),('other','Other')]:
 db.add_card(Card(cid,name,CardRarity.NORMAL,5,6,7,8,[],card_type='POWER_TYPE'))
 modes.set_card_metadata(cid,collections=['Mortal Kombat'] if cid!='other' else ['Other'])
rules={'effects':[],'disabled_stats':[],'abilities_enabled':True,'passives_enabled':True}
profiles={m:{'enabled':True,'selection_weight':100,'rules':dict(rules)} for m in ['quick','three_round']}
profiles['deck']={'enabled':True,'selection_weight':100,'rules':{'compare_stat':'power','trait_ranks':[],'stat_tiebreak_enabled':True}}
ArenaRegistry(db).create_draft('hell_arena',{'name_fa':'Hell','name_en':'Hell','emoji':'H','description_fa':'Synthetic QA ground','profiles':profiles,'platform':{'telegram':{'enabled':True},'miniapp':{'enabled':False}}},'synthetic-browser-qa')
api=WebAPI(db);http=make_server('127.0.0.1',0,api.app,threaded=True)
print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
let browser;const stderr=[];server.stderr.on('data',d=>stderr.push(d.toString()));
try{
 const port=await new Promise((resolve,reject)=>{let output='';const timer=setTimeout(()=>reject(Error('startup '+stderr.join(''))),30000);server.stdout.on('data',d=>{output+=d;const found=output.match(/READY:(\d+)/);if(found){clearTimeout(timer);resolve(Number(found[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('exit '+code+' '+stderr.join(''))));});
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1250,height:950}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());
 const base=`http://127.0.0.1:${port}`;
 await page.goto(base+'/arenas');await page.locator('#adminToken').fill('qa-arena-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});
 await page.locator('[data-id="hell_arena"]').click();await page.locator('[data-tab="rules"]').click();
 await page.locator('#addEffect').click();
 assert.deepEqual(errors,[]);
 const first=page.locator('#effects .effect-row').nth(0);
 await first.locator('.selector').selectOption('collection');
 await first.locator('.collection-choices input[type=checkbox][value="Mortal Kombat"]').check();
 await first.locator('.delta').fill('2');
 await first.locator('summary').click();
 await first.locator('.exclude-choices input[type=checkbox][value="subzero"]').check();
 await page.locator('#addEffect').click();const second=page.locator('#effects .effect-row').nth(1);
 await second.locator('.selector').selectOption('cards');await second.locator('.card-choices input[type=checkbox][value="subzero"]').check();await second.locator('.delta').fill('-2');
 await second.locator('summary').click();await second.locator('.rarity-choices input[type=checkbox][value="legend"]').check();
 await page.locator('#addThreeEffect').click();const three=page.locator('#threeEffects .effect-row');await three.locator('.selector').selectOption('all');await three.locator('.stat').selectOption('speed');await three.locator('.delta').fill('-1');
 await page.locator('#addDeckEffect').click();const deck=page.locator('#deckEffects .effect-row');await deck.locator('.selector').selectOption('cards');await deck.locator('.card-choices input[type=checkbox][value="scorpion"]').check();await deck.locator('.delta').fill('3');
 const saved=page.waitForResponse(r=>r.url().endsWith('/api/arenas/hell_arena/draft')&&r.request().method()==='PUT');await page.locator('#saveDraft').click();assert.equal((await saved).status(),200);await page.waitForFunction(()=>!document.querySelector('#saveDraft').disabled);
 assert.equal(await page.locator('#effects .effect-row').count(),2);
 assert.ok(await page.locator('#effects .effect-row').first().locator('.exclude-choices input[value="subzero"]').isChecked());
 const headers={'X-Admin-Token':'qa-arena-token'};
 const response=await page.request.get(base+'/api/arenas/hell_arena/preview?mode=quick',{headers});const preview=await response.json();
 assert.ok(preview.rules_summary.includes('Mortal Kombat')&&preview.rules_summary.includes('Sub Zero')&&preview.rules_summary.includes('-2'));
 assert.ok(preview.arena.effects[1].label.includes('Legend'));
 await page.setViewportSize({width:390,height:844});
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.screenshot({path:path.join(root,'arena-selectors-mobile.png'),fullPage:true});
 const published=page.waitForResponse(r=>r.url().endsWith('/api/arenas/hell_arena/publish')&&r.request().method()==='POST');await page.locator('#applyChanges').click();assert.equal((await published).status(),200);await page.waitForFunction(()=>!document.querySelector('#applyChanges').disabled);
 const get=await page.request.get(base+'/api/arenas/hell_arena',{headers});const data=await get.json();
 const text=JSON.stringify(data);assert.ok(text.includes('exclude_card_ids')&&text.includes('legend')&&text.includes('scorpion'));
 assert.deepEqual(errors,[]);
 console.log('PASS: real admin edits collection/card/all targets, exceptions and forms independently for Quick/three-round/Deck; save, preview, publication and mobile layout.');
}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
