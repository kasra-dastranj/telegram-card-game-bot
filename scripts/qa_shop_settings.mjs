// Real local Flask + disposable SQLite, admin edits reflected in the built Mini App.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-shop-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',DB_PATH:path.join(root,`shop-${Date.now()}.db`),ARENA_ADMIN_TOKEN:'qa-shop-token',TELBATTLE_HELP_MEDIA_ROOT:path.join(root,'media')};
env.DATABASE_PATH=env.DB_PATH;
for(const key of ['BOT_TOKEN','ADMIN_API_TOKEN','RUN_LIVE_TELEGRAM_TESTS'])delete env[key];
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os,sqlite3
from PIL import Image
from core.database import DatabaseManager
from web.web_api import WebAPI
from werkzeug.serving import make_server
db=DatabaseManager(os.environ['DB_PATH'])
db.get_or_create_player(101,first_name='Test player')
with sqlite3.connect(db.db_path) as conn:
    conn.execute("UPDATE foundation_settings SET value_json='true' WHERE key='progression_v2_enabled'")
    conn.execute('UPDATE players SET coins=1000,hearts=1')
Image.new('RGBA',(320,240),(70,100,150,180)).save(os.path.join(os.path.dirname(db.db_path),'sample.png'))
admin=WebAPI(db)
import web.miniapp_api as mini
mini.db=db;mini.DB_PATH=db.db_path;mini.app.config.update(TESTING=True,DEBUG=True)
def app(environ,start_response):
    p=environ['PATH_INFO']
    target=mini.app if p.startswith('/api/v1/') or p.startswith('/miniapp-assets/') else admin.app
    return target(environ,start_response)
http=make_server('127.0.0.1',0,app)
print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
const stderr=[];server.stderr.on('data',data=>stderr.push(data.toString()));let browser;
try{
 const port=await new Promise((resolve,reject)=>{let out='';const timer=setTimeout(()=>reject(Error('Flask startup timeout')),30000);server.stdout.on('data',data=>{out+=data;const m=out.match(/READY:(\d+)/);if(m){clearTimeout(timer);resolve(Number(m[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('Flask exit '+code+' '+stderr.join(''))));});
 const base=`http://127.0.0.1:${port}`;
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const admin=await browser.newPage({viewport:{width:1100,height:950}}),errors=[];
 admin.on('pageerror',e=>errors.push(e.message));admin.on('dialog',d=>d.accept());
 await admin.goto(base+'/shop-settings');await admin.locator('#token').fill('qa-shop-token');await admin.locator('#connect').click();await admin.locator('#workspace').waitFor({state:'visible'});
 await admin.locator('#item').selectOption('1');
 await admin.locator('[data-path="items.1.title"]').fill('بلیت نقره‌ای');
 await admin.locator('[data-path="items.1.description"]').fill('توضیح بلیت تازه');
 await admin.locator('[data-path="items.1.price"]').fill('37');
 await admin.locator('[data-tab="coins"]').click();
 await admin.locator('[data-path="coins.text"]').fill('برای سفارش با @TestAdmin صحبت کن.');
 await admin.locator('[data-path="coins.custom_text"]').fill('تعداد دلخواه را به @TestAdmin بگو.');
 await admin.locator('#addPackage').click();
 await admin.locator('[data-path="coins.packages.0.title"]').fill('بستهٔ آزمایشی');
 await admin.locator('[data-path="coins.packages.0.coins"]').fill('100');
 await admin.locator('[data-path="coins.packages.0.price_toman"]').fill('10000');
 await admin.locator('[data-path="coins.packages.0.enabled"]').check();
 await admin.locator('[data-tab="custom"]').click();
 await admin.locator('[data-path="custom.text"]').fill('شخصیت خودت را بساز!\nبرای سفارش @TestAdmin\n<img src=x onerror=alert(1)>');
 await admin.locator('#image').setInputFiles(path.join(root,'sample.png'));await admin.locator('#imagePreview').waitFor({state:'visible'});
 const saved=admin.waitForResponse(r=>r.url().endsWith('/api/shop-admin/catalog')&&r.request().method()==='PUT');
 await admin.locator('#save').click();assert.equal((await saved).status(),200);
 await admin.waitForFunction(()=>!document.querySelector('#save').disabled);
 await admin.screenshot({path:path.join(root,'admin-custom-desktop.png'),fullPage:true});
 await admin.setViewportSize({width:390,height:844});await admin.locator('[data-tab="coins"]').click();
 assert.ok(await admin.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await admin.screenshot({path:path.join(root,'admin-coins-mobile.png'),fullPage:true});

 const context=await browser.newContext({viewport:{width:390,height:844},isMobile:true,hasTouch:true,reducedMotion:'reduce'});
 await context.addInitScript(()=>localStorage.setItem('telbattle:onboarding:v1','done'));
 const app=await context.newPage();app.on('pageerror',e=>errors.push(e.message));
 await app.route('https://telegram.org/**',r=>r.fulfill({body:''}));
 await app.route('**/api/v1/**',r=>r.continue({headers:{...r.request().headers(),'X-Debug-User-Id':'101'}}));
 await app.goto(base+'/miniapp-assets/index.html',{waitUntil:'networkidle'});
 await app.locator('[data-action="hub-shop"]').first().click();await app.locator('[data-action="shop-order"][data-value="coins"]').waitFor();
 const baseline=await app.request.get(base+'/api/v1/profile',{headers:{'X-Debug-User-Id':'101'}});
 const walletBefore=(await baseline.json()).coins;
 assert.ok((await app.locator('.shop-items').first().innerText()).includes('بلیت نقره‌ای'));
 await app.locator('[data-action="v2-quote"][data-value="silver_ticket"]').click();await app.locator('[role="alertdialog"]').waitFor();
 assert.ok((await app.locator('[role="alertdialog"]').innerText()).includes('۳۷'));
 await app.locator('[data-action="v2-cancel"]').click();
 await app.locator('[data-action="shop-order"][data-value="coins"]').click();
 assert.ok((await app.locator('.hub-scroll').innerText()).includes('بستهٔ آزمایشی'));
 const pack=app.locator('[data-action="shop-package"]').first();await pack.click();
 assert.equal(await app.locator('.shop-authored-text a').first().getAttribute('href'),'https://t.me/TestAdmin');
 await app.screenshot({path:path.join(root,'miniapp-coins.png')});
 await app.locator('[data-action="shop-package"][data-value="custom"]').click();assert.ok((await app.locator('.hub-scroll').innerText()).includes('تعداد دلخواه را'));
 await app.locator('[data-action="shop-items"]').click();
 await app.locator('[data-action="shop-order"][data-value="custom"]').click();await app.locator('.shop-custom-image').waitFor();
 assert.ok((await app.locator('.shop-authored-text').innerText()).includes('<img src=x onerror=alert(1)>'));
 assert.equal(await app.locator('.shop-authored-text img').count(),0);
 assert.ok(await app.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await app.screenshot({path:path.join(root,'miniapp-custom.png')});
 const profile=await app.request.get(base+'/api/v1/profile',{headers:{'X-Debug-User-Id':'101'}});
 assert.equal((await profile.json()).coins,walletBefore); // Initial account rewards precede this browsing check.
 assert.deepEqual(errors,[]);
 console.log('PASS: shared admin price/name, package creation, custom photo, mobile layout, live Mini App quote, manual package/custom quantity, clickable admin text and escaped markup; wallet untouched.');
 await context.close();
}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
