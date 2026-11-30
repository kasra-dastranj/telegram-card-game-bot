// Run after npm run build; uses local synthetic API responses only.
import {chromium} from 'playwright';
import {existsSync,mkdirSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import fs from 'node:fs/promises';
import http from 'node:http';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve(fileURLToPath(new URL('../dist/',import.meta.url)));
const output='.test-tmp-ability-shop';mkdirSync(output,{recursive:true});
const server=http.createServer(async(req,res)=>{
 const pathname=new URL(req.url,'http://localhost').pathname;
 const relative=pathname.replace(/^\/miniapp-assets\//,'')||'index.html',file=path.resolve(root,relative);
 if(!file.startsWith(root+path.sep)){res.writeHead(404).end();return;}
 try {const data=await fs.readFile(file);res.setHeader('Content-Type',file.endsWith('.js')?'text/javascript':file.endsWith('.css')?'text/css':'text/html');res.end(data);}
 catch {res.writeHead(404).end();}
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
const base=`http://127.0.0.1:${server.address().port}/miniapp-assets/`;
const browser=await chromium.launch({headless:true,executablePath:process.env.PLAYWRIGHT_BROWSER_PATH || (existsSync('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe')?'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe':undefined)});
try {
 for(const viewport of [{width:375,height:667},{width:390,height:844}]){
  const context=await browser.newContext({viewport,isMobile:true,hasTouch:true,reducedMotion:'reduce'});
  await context.addInitScript(()=>localStorage.setItem('telbattle:onboarding:v1','done'));
  const page=await context.newPage(),errors=[];page.on('pageerror',error=>errors.push(error.message));
  await page.route('https://telegram.org/**',route=>route.fulfill({body:''}));
  let coins=100,purchases=0,quotes=0,failCatalog=true;
  const keys=['reveal_opponent','reroll_arena',...['weaken','lock'].flatMap(prefix=>['power','speed','iq','popularity'].map(stat=>prefix+'_'+stat))];
  const products=keys.map((key,index)=>({key,title:index===0?'مشاهدهٔ کارت حریف':`ابیلیتی ${index}`,description:'توضیح اثر ابیلیتی در مبارزه',quantity:5,price:index===2?200:20,enabled:index!==3}));
  const profile=()=>({user_id:1,first_name:'QA',level:1,hearts:8,max_hearts:8,coins,current_xp:0,xp_to_next_level:100,total_score:0,progression_v2_enabled:true,counts:{cards:0,decks:0,missions_ready:0,rarities:{}},economy:{items:{},capacity:{slots:3,max_hearts:8},shop:{},silver_claim_tickets:3}});
  await page.route('**/api/v1/**',async route=>{
   const req=route.request(),endpoint=new URL(req.url()).pathname.replace('/api/v1','');let value;
   if(endpoint==='/profile')value=profile();
   else if(endpoint==='/cards')value={cards:[],total:0,page:1,page_count:1,limit:20};
   else if(endpoint==='/custom/settings')value={quick_friendly_enabled:false};
   else if(endpoint==='/economy/abilities'){
    if(failCatalog){failCatalog=false;return route.fulfill({status:503,json:{error:'Temporary catalog failure'}});}
    value={products};
   }
   else if(endpoint==='/economy/quote'){quotes++;assert.equal(req.postDataJSON().item,'ability:reveal_opponent');value={quote_id:'quote-'+quotes,price:20,config_version:1};}
   else if(endpoint==='/economy/purchase'){purchases++;coins-=20;products[0].quantity++;value={profile:profile(),abilities:products};}
   else throw Error('Unmocked API '+endpoint);
   return route.fulfill({json:value});
  });
  await page.goto(base,{waitUntil:'networkidle'});
  await page.locator('[data-action="hub-shop"]').first().click();
  await page.getByText('دریافت ابیلیتی‌ها انجام نشد.').waitFor();
  await page.getByRole('button',{name:'تلاش دوباره',exact:true}).click();
  await page.locator('.ability-shop-item').first().waitFor();
  assert.equal(await page.locator('.ability-shop-item').count(),10);
  assert.ok(await page.locator('[data-ability="weaken_power"] button').isDisabled());
  assert.ok(await page.locator('[data-ability="weaken_speed"] button').isDisabled());
  const buy=()=>page.locator('[data-value="ability:reveal_opponent"]').click();
  await buy();await page.getByRole('alertdialog').waitFor();
  assert.ok((await page.getByRole('alertdialog').innerText()).includes('مشاهدهٔ کارت حریف'));
  const box=await page.locator('[data-action="v2-buy"]').boundingBox();assert.ok(box.y>=0&&box.y+box.height<=viewport.height);
  assert.equal(purchases,0);await page.screenshot({path:`${output}/confirm-${viewport.width}.png`});
  await page.locator('[data-action="v2-cancel"]').click();assert.equal(purchases,0);
  await buy();await page.locator('[data-action="v2-buy"]:not([disabled])').waitFor();
  await page.evaluate(()=>{const button=document.querySelector('[data-action="v2-buy"]');button.click();button.click();});
  await page.waitForFunction(()=>!document.querySelector('[role="alertdialog"]'));
  assert.equal(purchases,1);assert.equal(coins,80);
  assert.ok((await page.locator('[data-ability="reveal_opponent"] .ability-stock').innerText()).includes('۶'));
  await page.locator('[data-ability="reveal_opponent"]').scrollIntoViewIfNeeded();
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.screenshot({path:`${output}/abilities-${viewport.width}.png`});
  assert.deepEqual(errors,[]);console.log(JSON.stringify({viewport:viewport.width,purchases,coins,passed:true}));await context.close();
 }
} finally {await browser.close();await new Promise(resolve=>server.close(resolve));}
