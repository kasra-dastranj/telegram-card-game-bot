// Offline acceptance: real Flask APIs + temporary SQLite, no Telegram requests.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-rare-instances');fs.mkdirSync(root,{recursive:true});
const database=path.join(root,`browser-${Date.now()}.db`);
const env={...process.env,DATABASE_PATH:database,DB_PATH:database,PYTHONUTF8:'1',ARENA_ADMIN_TOKEN:'qa-rare-token'};
for(const key of ['BOT_TOKEN','ADMIN_API_TOKEN','RUN_LIVE_TELEGRAM_TESTS'])delete env[key];
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os
from core.database import DatabaseManager
from core.models import Card,CardRarity
from web.web_api import WebAPI
from systems.rare_delivery import set_supply,deliver
from systems.rare_instances import select,transfer
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DB_PATH'])
for user in (101,102):db.get_or_create_player(user,first_name='Owner '+str(user))
db.add_card(Card('rare','Deadpool',CardRarity.RARE,7,8,6,9,[],biography='A numbered collectible'))
db.add_card(Card('normal','Normal',CardRarity.NORMAL,5,5,5,5,[]))
admin=WebAPI(db)
set_supply(db,'qa','rare',20,None)
deliver(db,'qa',101,'rare','one');deliver(db,'qa',101,'rare','two');deliver(db,'qa',102,'rare','three')
select(db,102,'rare',3)
transfer(db,'qa','rare',2,101,102,'qa-second-copy')
for index in range(4,13):deliver(db,'qa',102,'rare','qa-copy-'+str(index))
import web.miniapp_api as mini
mini.db=db;mini.DB_PATH=db.db_path
mini.app.config.update(TESTING=True,DEBUG=True)
def app(environ,start_response):
 path=environ['PATH_INFO']
 return (admin.app if path=='/rare-cards' or path.startswith('/api/rare/') else mini.app)(environ,start_response)
http=make_server('127.0.0.1',0,app)
print('READY:'+str(http.server_port),flush=True)
http.serve_forever()
`],{env,windowsHide:true});
const stderr=[];server.stderr.on('data',data=>stderr.push(data.toString()));let browser;
try{
 const port=await new Promise((resolve,reject)=>{let out='';const timer=setTimeout(()=>reject(Error('Flask startup timeout')),30000);server.stdout.on('data',data=>{out+=data;const match=out.match(/READY:(\d+)/);if(match){clearTimeout(timer);resolve(Number(match[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('Flask exited '+code+' '+stderr.join(''))));});
 const base=`http://127.0.0.1:${port}`;
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const admin=await browser.newPage({viewport:{width:1100,height:850}}),errors=[];
 admin.on('pageerror',error=>errors.push(error.message));admin.on('dialog',dialog=>dialog.accept());
 await admin.goto(base+'/rare-cards');await admin.locator('#token').fill('qa-rare-token');await admin.locator('#connect').click();await admin.locator('#workspace').waitFor({state:'visible'});
 await admin.locator('#loadInstances').click();await admin.waitForFunction(()=>document.querySelector('#instance').options.length===12);
 await admin.locator('#instance').selectOption('1');await admin.locator('#playerQuery').fill('102');await admin.locator('#findPlayer').click();await admin.locator('#players button').first().click();
 const transfer=admin.waitForResponse(response=>response.url().endsWith('/api/rare/transfer'));
 await admin.locator('#transfer').click();assert.equal((await transfer).status(),200);
 await admin.waitForFunction(()=>document.querySelector('#message').textContent.includes('همان نسخهٔ #1'));
 assert.ok((await admin.locator('#counts').innerText()).includes('تحویل‌شده: 12'));
 await admin.locator('#instance').selectOption('1');assert.ok((await admin.locator('#instance option:checked').innerText()).includes('102'));
 await admin.locator('#instance').scrollIntoViewIfNeeded();await admin.screenshot({path:path.join(root,'admin-transfer.png')});
 await admin.setViewportSize({width:390,height:844});await admin.locator('#transfer').scrollIntoViewIfNeeded();
 assert.ok(await admin.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await admin.screenshot({path:path.join(root,'admin-transfer-mobile.png')});
 const context=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,reducedMotion:'reduce'});
 await context.addInitScript(()=>localStorage.setItem('telbattle:onboarding:v1','done'));
 const app=await context.newPage();app.on('pageerror',error=>errors.push(error.message));
 await app.route('https://telegram.org/**',route=>route.fulfill({body:''}));
 await app.route('**/api/v1/**',route=>route.continue({headers:{...route.request().headers(),'X-Debug-User-Id':'102'}}));
 await app.goto(base+'/miniapp-assets/index.html',{waitUntil:'networkidle'});
 await app.locator('[data-action="open-collection"]').first().click();
 await app.locator('[data-action="card-detail"][data-id="rare"]').click();
 await app.locator('#rare-copy').waitFor();assert.equal(await app.locator('#rare-copy').inputValue(),'3');
 await app.locator('#rare-copy').selectOption('1');await app.waitForFunction(()=>document.querySelector('.card-sheet h2')?.textContent.includes('#1'));
 assert.ok((await app.locator('.rare-instance').innerText()).includes('نسخهٔ اول'));
 await app.locator('[data-action="rare-pin"]').click();await app.locator('[data-action="rare-unpin"]').waitFor();
 for(let serial=2;serial<=10;serial++){
  await app.locator('#rare-copy').selectOption(String(serial));
  await app.waitForFunction(value=>document.querySelector('.card-sheet h2')?.textContent.includes('#'+value),serial);
  await app.locator('[data-action="rare-pin"]').click();
  await app.waitForFunction(()=>!document.querySelector('[data-action="rare-pin"]')?.hasAttribute('disabled'));
 }
 await app.locator('#rare-copy').selectOption('2');await app.locator('.rare-edition--second').waitFor();
 await app.screenshot({path:path.join(root,'miniapp-second-edition.png')});
 await app.locator('[data-action="rare-proof"]').first().click();await app.locator('dialog').waitFor();
 assert.ok((await app.locator('dialog').innerText()).includes('Owner 102'));
 assert.ok(!(await app.locator('dialog').innerText()).includes('تاریخ'));
 assert.ok((await app.locator('dialog').innerText()).includes('تعداد کل کارت‌ها'));
 assert.ok(!(await app.locator('dialog').innerText()).includes('عرضه‌شده'));
 assert.equal(await app.locator('dialog button').count(),1);
 await app.screenshot({path:path.join(root,'miniapp-proof.png')});
 await app.locator('dialog').getByRole('button',{name:'بستن',exact:true}).click();
 await app.locator('#rare-copy').scrollIntoViewIfNeeded();assert.ok(await app.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await app.screenshot({path:path.join(root,'miniapp-copy-picker.png')});
 await app.locator('button[data-action="close-card-detail"]').click();await app.locator('[data-action="open-profile"]').first().click();
 await app.getByText('کلکسیون کمیاب',{exact:false}).first().waitFor();assert.equal(await app.locator('.rare-collection .rare-instance').count(),10);
 assert.equal(await app.locator('.rare-collection .rare-edition--first').count(),1);
 assert.equal(await app.locator('.rare-collection .rare-edition--second').count(),1);
 assert.equal(await app.locator('.rare-collection .rare-edition--third').count(),1);
 await app.screenshot({path:path.join(root,'miniapp-showcase.png')});
 await app.locator('.rare-collection [data-action="rare-unpin"]').nth(1).click();await app.waitForFunction(()=>document.querySelectorAll('.rare-collection .rare-instance').length===9);
 assert.deepEqual(errors,[]);console.log('PASS: real API/SQLite transfer, stable serial/supply, mobile picker, first edition, live proof and profile showcase.');
 await context.close();
}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
