// Real local lesson editor and API, with synthetic cards and private media only.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-mode-lessons-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',ARENA_ADMIN_TOKEN:'qa-lesson-token',DATABASE_PATH:path.join(root,`lessons-${Date.now()}.db`),TELBATTLE_HELP_MEDIA_ROOT:path.join(root,'media')};
delete env.BOT_TOKEN;delete env.ADMIN_API_TOKEN;delete env.RUN_LIVE_TELEGRAM_TESTS;
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os,sqlite3
from io import BytesIO
from PIL import Image
from flask import jsonify,send_file
from core.database import DatabaseManager
from core.models import Card,CardRarity
from systems.game_mode_system import GameModeSystem
from systems import learning,mode_learning,learning_content
from web.web_api import WebAPI
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DATABASE_PATH']);db.get_or_create_player(1)
for index in range(6):db.add_card(Card('qa-'+str(index),'Character '+str(index),CardRarity.NORMAL,5,6,7,8,[]))
modes=GameModeSystem(db);api=WebAPI(db)
@api.app.route('/qa/image')
def image():
    raw=BytesIO();Image.new('RGB',(140,140),'navy').save(raw,'PNG');raw.seek(0);return send_file(raw,mimetype='image/png')
@api.app.route('/qa/lesson/<mode>')
def lesson(mode):
    learning.skip(db,1);value=mode_learning.begin(db,1,mode,modes)
    with sqlite3.connect(db.db_path) as c:claims=c.execute("SELECT COALESCE(SUM(quantity),0) FROM player_economy_items WHERE user_id=1 AND item='free_silver_claim'").fetchone()[0]
    return jsonify(state=value,entry=learning_content.entry(db,'mode-'+mode+'-intro'),claims=claims)
http=make_server('127.0.0.1',0,api.app,threaded=True)
print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
let browser;const stderr=[];server.stderr.on('data',d=>stderr.push(d.toString()));
try{
 const port=await new Promise((resolve,reject)=>{let output='';const timer=setTimeout(()=>reject(Error('startup '+stderr.join(''))),30000);server.stdout.on('data',d=>{output+=d;const found=output.match(/READY:(\d+)/);if(found){clearTimeout(timer);resolve(Number(found[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('exit '+code+' '+stderr.join(''))));});
 const base=`http://127.0.0.1:${port}`;
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];page.on('pageerror',e=>errors.push(e.message));page.on('dialog',d=>d.accept());
 await page.goto(base+'/learning');await page.locator('#token').fill('qa-lesson-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});
 const image=await (await page.request.get(base+'/qa/image')).body();
 for(const mode of ['deck','easy']){
   await page.locator('#entryFilter').selectOption(mode);assert.ok(await page.locator('#entries button').count()>10);assert.ok(await page.locator('#remove').isHidden());
   await page.locator('#text').fill(`QA ${mode} editable intro`);
   const upload=page.waitForResponse(r=>r.url().endsWith('/api/learning/media')&&r.request().method()==='POST');await page.locator('#upload').setInputFiles({name:'lesson.png',mimeType:'image/png',buffer:image});assert.equal((await upload).status(),201);await page.locator('#media img').waitFor();await page.waitForFunction(()=>!document.querySelector('#save').disabled);
   const save=page.waitForResponse(r=>r.url().endsWith('/api/learning/catalog')&&r.request().method()==='PUT');await page.locator('#save').click();assert.equal((await save).status(),200);await page.waitForFunction(()=>!document.querySelector('#save').disabled);
   const result=await (await page.request.get(base+'/qa/lesson/'+mode)).json();assert.equal(result.entry.text,`QA ${mode} editable intro`);assert.equal(result.entry.media.length,1);assert.equal(result.state.data.lesson_mode,mode);assert.equal(result.claims,0);
 }
 await page.locator('#entryFilter').selectOption('quick');assert.equal(await page.locator('#entries button').count(),14);
 await page.locator('#entryFilter').selectOption('deck');await page.screenshot({path:path.join(root,'deck-editor.png'),fullPage:true});
 await page.setViewportSize({width:390,height:844});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.screenshot({path:path.join(root,'lesson-editor-mobile.png'),fullPage:true});
 await page.locator('#disconnect').click();assert.ok(await page.locator('#workspace').isHidden());assert.deepEqual(errors,[]);
 console.log('PASS: independent Quick/Deck/Easy editor filters, fixed stages, editable text/photo persisted to actual lesson data, private media preview, no automatic claims, mobile layout and logout.');
}catch(error){throw new Error(String(error)+'\n'+stderr.join(''));}
finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
