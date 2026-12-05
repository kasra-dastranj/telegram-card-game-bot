// Real local Flask/SQLite, admin uploads, and production-built Mini App.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-achievements-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',DB_PATH:path.join(root,`ach-${Date.now()}.db`),ARENA_ADMIN_TOKEN:'qa-ach-token'};env.DATABASE_PATH=env.DB_PATH;
for(const key of ['BOT_TOKEN','ADMIN_API_TOKEN','RUN_LIVE_TELEGRAM_TESTS'])delete env[key];
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os,sqlite3
from pathlib import Path
from flask import jsonify,send_from_directory
from PIL import Image,ImageDraw
from core.database import DatabaseManager
from core.models import Card,CardRarity
from web.web_api import WebAPI
from systems.objectives import emit_in
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DB_PATH']);db.get_or_create_player(1,first_name='Test')
db.add_card(Card('qa-hero','Test hero',CardRarity.NORMAL,5,5,5,5,[]));db.add_card_to_player(1,'qa-hero')
with sqlite3.connect(db.db_path) as c:
    c.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
    c.execute('UPDATE players SET coins=1000')
image=Image.new('RGBA',(128,128));ImageDraw.Draw(image).ellipse((25,10,110,120),fill='gold');image.save(Path(db.db_path).parent/'portrait.png')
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
def application(environ,start_response):return (mini.app if environ['PATH_INFO'].startswith('/api/v1/') else api.app)(environ,start_response)
http=make_server('127.0.0.1',0,application);print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
let browser;const stderr=[];server.stderr.on('data',data=>stderr.push(data.toString()));
try{
 const port=await new Promise((resolve,reject)=>{let out='';const timer=setTimeout(()=>reject(Error('startup '+stderr.join(''))),30000);server.stdout.on('data',d=>{out+=d;const m=out.match(/READY:(\d+)/);if(m){clearTimeout(timer);resolve(Number(m[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('exit '+code+' '+stderr.join(''))));});
 const base=`http://127.0.0.1:${port}`;
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1100,height:950}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());await page.route('https://**',r=>r.abort());
 async function login(){await page.locator('#token').fill('qa-ach-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});}
 await page.goto(base+'/avatar-items');await login();
 for(const [id,mode,price] of [['prizehead','reward',0],['shophead','shop',25]]){
  await page.locator('#newFreeFace').click();await page.locator('#freeId').fill(id);await page.locator('#freeTitle').fill(id);await page.locator('#faceAccess').selectOption(mode);if(price)await page.locator('#facePrice').fill(String(price));
  const uploaded=page.waitForResponse(r=>r.url().endsWith('/api/avatar-admin/media'));await page.locator('#freeFile').setInputFiles(path.join(root,'portrait.png'));assert.equal((await uploaded).status(),200);await page.waitForFunction(()=>!document.querySelector('#saveFree').disabled);
  const saved=page.waitForResponse(r=>r.url().endsWith('/api/avatar-admin/free-faces'));await page.locator('#saveFree').click();assert.equal((await saved).status(),200);await page.waitForFunction(()=>!document.querySelector('#saveFree').disabled);assert.equal(await page.locator('#faceAccess').inputValue(),mode);
 }
 await page.goto(base+'/');await page.locator('a[href="achievements-admin"]').click();await login();await page.locator('[data-action="new"]').click();
 await page.locator('[data-path="missions.0.definition.title"]').fill('First victory');await page.locator('[data-path="missions.0.definition.goals.0.target"]').fill('1');
 const id=await page.locator('#missionSelect').inputValue();await page.locator(`[data-path="badges.${id}.title"]`).fill('Slayer');
 await page.locator('[data-kind="missions.0.definition.rewards.1"]').selectOption('avatar_face');await page.locator('[data-path="missions.0.definition.rewards.1.item"]').selectOption('prizehead');
 const uploaded=page.waitForResponse(r=>r.url().endsWith('/api/avatar-admin/media'));await page.locator('#badgeFile').setInputFiles(path.join(root,'portrait.png'));assert.equal((await uploaded).status(),200);await page.waitForFunction(()=>!document.querySelector('#reload').disabled);
 const saved=page.waitForResponse(r=>r.url().endsWith('/api/achievement-admin')&&r.request().method()==='PUT');await page.locator('#save').click();assert.equal((await saved).status(),200);await page.waitForFunction(()=>!document.querySelector('#reload').disabled);
 const published=page.waitForResponse(r=>r.url().endsWith('/api/achievement-admin')&&r.request().method()==='POST');await page.locator('[data-action="publish"]').click();assert.equal((await published).status(),200);await page.waitForFunction(()=>!document.querySelector('#reload').disabled);
 await page.screenshot({path:path.join(root,'achievement-admin.png'),fullPage:true});await page.request.post(base+'/qa/win');
 const player=await browser.newPage({viewport:{width:430,height:900}});player.on('pageerror',e=>errors.push(e.message));await player.route('https://**',r=>r.abort());await player.goto(base+'/miniapp-assets/');await player.locator('[data-action="onboarding-skip"]').click();await player.locator('[data-action="hub-progress"]').first().click();await player.locator('[data-action="open-achievements"]').click();
 await player.locator('[data-action="claim-achievement"]').click();await player.locator('[data-action="select-medal"][data-id]').click();await player.locator('[data-action="select-medal"]:not([data-id])').waitFor();
 await player.screenshot({path:path.join(root,'achievement-player.png'),fullPage:true});
 await player.locator('[data-action="open-profile"]').first().click();await player.locator('[aria-label="مدال پروفایل"]').waitFor();await player.screenshot({path:path.join(root,'medal-profile.png'),fullPage:true});
 await player.locator('[data-action="open-avatars"]').first().click();await player.locator('[data-action="avatar-tab"][data-value="face"]').click();
 await player.locator('[data-action="v2-quote"][data-value="avatar:face:shophead"]').click();await player.locator('[data-action="v2-buy"]').click();
 await player.locator('.avatar-option').filter({has:player.locator('h3',{hasText:'prizehead'})}).locator('[data-action="avatar-face"]').click();await player.locator('[data-action="avatar-save"]').click();
 const catalog=await (await player.request.get(base+'/api/v1/avatar',{headers:{'X-Debug-User-Id':'1'}})).json();assert.equal(catalog.selections.profile.face.free_face_id,'prizehead');assert.ok(catalog.faces.some(f=>f.free_face_id==='shophead'));
 assert.deepEqual(errors,[]);console.log('PASS: independent reward/shop head upload, achievement medal image and publication, Mini App manual claim, pin/profile rendering, head purchase and reward-head selection.');
}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
