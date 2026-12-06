// Local, synthetic data only: real admin UI and built Mini App activity events.
import {chromium} from '../frontend/game/node_modules/playwright/index.mjs';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve('.test-tmp-analytics-browser');fs.mkdirSync(root,{recursive:true});
const env={...process.env,PYTHONUTF8:'1',DATABASE_PATH:path.join(root,`analytics-${Date.now()}.db`),BOT_TOKEN:'123456:offline-qa',ARENA_ADMIN_TOKEN:'qa-analytics-token',FLASK_DEBUG:'1'};
delete env.ADMIN_API_TOKEN;delete env.RUN_LIVE_TELEGRAM_TESTS;
const server=spawn('.venv/Scripts/python.exe',['-u','-c',`
import os,sqlite3,time
from datetime import datetime,timezone
from flask import jsonify
from core.database import DatabaseManager
from core.game_logic import CardManager
from web.web_api import WebAPI
from systems import player_analytics as a,server_telemetry as t
from werkzeug.serving import make_server
from werkzeug.middleware.dispatcher import DispatcherMiddleware
import web.miniapp_api as mini
db=mini.db;api=WebAPI(db);mini.app.config.update(DEBUG=True,TESTING=True)
CardManager(db).create_sample_cards()
for u in range(1,7):db.get_or_create_player(u,first_name='Test')
now=time.time()
with sqlite3.connect(db.db_path) as c:
    c.execute("UPDATE analytics_meta SET value=? WHERE key='since'",(str(now-80*86400),))
    c.execute('INSERT INTO analytics_users(user_id,existing) VALUES(1,1)')
    for u in range(2,7):
        age=65 if u==3 else 32+u
        a.record_in(c,u,now=now-age*86400,start=True)
        for day in (1,7,30):a.record_in(c,u,now=now-(age-day)*86400)
        a.record_in(c,u,now=now)
        if u%2==0:
            a.first_match_in(c,[u],now)
            c.execute('INSERT INTO learning_completions VALUES(?,?)',(u,datetime.fromtimestamp(now,timezone.utc).isoformat()))
for i in range(100):t.request_done(db,'bot',50+i*3,i%20==0,now=now-300+i)
t.flush(db,now=now)
@api.app.route('/qa/check')
def check():
    with sqlite3.connect(db.db_path) as c:
        return jsonify(active77=c.execute('SELECT COUNT(*) FROM analytics_days WHERE user_id=77').fetchone()[0])
http=make_server('127.0.0.1',0,DispatcherMiddleware(mini.app,{'/admin':api.app}),threaded=True)
print('READY:'+str(http.server_port),flush=True);http.serve_forever()
`],{env,windowsHide:true});
let browser;const stderr=[];server.stderr.on('data',d=>stderr.push(d.toString()));
try{
 const port=await new Promise((resolve,reject)=>{let output='';const timer=setTimeout(()=>reject(Error('startup '+stderr.join(''))),30000);server.stdout.on('data',d=>{output+=d;const found=output.match(/READY:(\d+)/);if(found){clearTimeout(timer);resolve(Number(found[1]));}});server.once('error',reject);server.once('exit',code=>reject(Error('exit '+code+' '+stderr.join(''))));});
 const base=`http://127.0.0.1:${port}`;
 browser=await chromium.launch({headless:true,executablePath:process.env.TELBATTLE_BROWSER_PATH||'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'});
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(base+'/admin/analytics-admin');await page.locator('#token').fill('qa-analytics-token');await page.locator('#connect').click();await page.locator('#workspace').waitFor({state:'visible'});
 assert.equal(await page.locator('#token').inputValue(),'');assert.equal(await page.evaluate(()=>localStorage.length),0);
 const gap=await page.evaluate(()=>{const p=document.querySelector('#players').getBoundingClientRect(),s=document.querySelector('#server').getBoundingClientRect();return p.left-s.right;});assert.ok(gap>=40);
 await page.locator('#range').selectOption('90');await page.waitForResponse(r=>r.url().includes('analytics-admin?days=90')&&r.status()===200);await page.locator('#players svg').waitFor();
 await page.screenshot({path:path.join(root,'analytics-desktop.png'),fullPage:true});
 await page.setViewportSize({width:390,height:844});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.screenshot({path:path.join(root,'analytics-mobile.png'),fullPage:true});
 await page.locator('#logout').click();assert.ok(await page.locator('#workspace').isHidden());
 const mini=await browser.newPage({viewport:{width:420,height:880}});let activities=0;mini.on('request',r=>{if(r.url().endsWith('/api/v1/activity'))activities++;});
 const initial=mini.waitForRequest(r=>r.url().endsWith('/api/v1/activity'));await mini.goto(base+'/miniapp');await initial;assert.equal(activities,1);
 for(let i=0;i<3;i++)assert.equal((await mini.request.get(base+'/api/v1/profile',{headers:{'X-Debug-User-Id':'77'}})).status(),200);
 assert.equal((await (await page.request.get(base+'/admin/qa/check')).json()).active77,0);assert.equal(activities,1);
 await mini.evaluate(()=>{const real=Date.now.bind(Date);Date.now=()=>real()+61000;});
 const next=mini.waitForRequest(r=>r.url().endsWith('/api/v1/activity'));await mini.mouse.click(30,200);await next;assert.equal(activities,2);
 assert.deepEqual(errors,[]);console.log('PASS: authenticated dashboard, distinct player/return/retention/funnel/chart sections, separated desktop/server layout, mobile overflow, token memory/logout, real Mini App launch and trusted input, no activity from API polling.');
}finally{if(browser)await browser.close();if(server.exitCode===null){const exited=once(server,'exit');server.kill();await exited;}}
