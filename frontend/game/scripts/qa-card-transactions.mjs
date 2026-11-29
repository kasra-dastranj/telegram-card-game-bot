// Run after npm run build; uses local synthetic API responses only.
import {chromium} from 'playwright';
import {existsSync,mkdirSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import fs from 'node:fs/promises';
import http from 'node:http';
import path from 'node:path';
import assert from 'node:assert/strict';
const root=path.resolve(fileURLToPath(new URL('../dist/',import.meta.url)));
const output='.test-tmp-card-transactions';mkdirSync(output,{recursive:true});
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
  await page.route('**/card-images/**',route=>route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"><rect width="300" height="400" fill="#533080"/><text x="30" y="210" fill="white" font-size="22">UPGRADED CARD</text></svg>'}));
  let coins=1000,inventory={normal:3,epic:3,legend:1},sales=0,upgrades=0,version=1,rejectPrice=false,failDetail=false;
  const card=(rarity='normal')=>({card_id:'test-card',name:'Heisenberg',origin:'official',rarity,power:6,speed:5,iq:9,popularity:7,card_type:'IQ_TYPE',abilities:[],biography:'Biography '.repeat(50),image_url:`/card-images/${rarity}.svg`,inventory:{...inventory}});
  const profile=()=>({user_id:1,first_name:'QA',level:1,hearts:8,max_hearts:8,coins,current_xp:0,xp_to_next_level:100,total_score:0,progression_v2_enabled:true,counts:{cards:1,decks:0,missions_ready:0,rarities:{}},economy:{items:{upgrade_card:1},capacity:{slots:3,max_hearts:8},shop:{},silver_claim_tickets:3}});
  await page.route('**/api/v1/**',async route=>{
   const request=route.request(),url=new URL(request.url()),endpoint=url.pathname.replace('/api/v1','');let value;
   if(endpoint==='/profile')value=profile();
   else if(endpoint==='/cards')value={cards:[card()],total:1,page:1,page_count:1,limit:20};
   else if(endpoint==='/cards/test-card'){
    if(failDetail){failDetail=false;return route.fulfill({status:503,json:{error:'Synthetic refresh failure'}});}
    value=card();
   }
   else if(endpoint.endsWith('/sell/preview'))value={ok:true,price:version===1?10:15,config_version:version,rarity:request.postDataJSON().rarity};
   else if(endpoint.endsWith('/sell')){
    sales++;if(rejectPrice){rejectPrice=false;version=2;return route.fulfill({status:409,json:{error:'Price changed',error_code:'price_changed'}});}
    const amount=version===1?10:15;inventory[request.postDataJSON().rarity]--;coins+=amount;value={ok:true,coins:amount,profile:profile()};
   }
   else if(endpoint.endsWith('/fuse-copies/preview'))value={ok:true,required:3,upgrade_cards_required:1,xp:200,config_version:version};
   else if(endpoint.endsWith('/upgrade')){upgrades++;assert.equal(request.postDataJSON().target,'legend');inventory.epic-=3;inventory.legend++;failDetail=true;value={ok:true,card:card('legend'),xp_gained:200,profile:profile()};}
   else if(endpoint==='/custom/settings')value={quick_friendly_enabled:false};
   else throw Error('Unmocked API '+endpoint);
   return route.fulfill({json:value});
  });
  await page.goto(base,{waitUntil:'networkidle'});
  const click=action=>page.locator(`[data-action="${action}"]`).first().click();
  await click('open-collection');await click('card-detail');await page.locator('.card-stat-list').waitFor();
  const preview=()=>page.locator('[data-action="preview-sell"][data-value="normal"]').click();
  await preview();await page.locator('.card-sale-confirm').waitFor();
  const box=await page.locator('[data-action="confirm-sell"]').boundingBox();assert.ok(box.y>=0&&box.y+box.height<=viewport.height);
  assert.ok((await page.locator('.card-sale-confirm').innerText()).includes('۱۰'));assert.equal(sales,0);assert.equal(coins,1000);
  await page.screenshot({path:`${output}/card-sale-confirm-${viewport.width}.png`});
  await click('cancel-sell');assert.equal(sales,0);
  await preview();await page.locator('[data-action="confirm-sell"]:not([disabled])').waitFor();
  await page.evaluate(()=>{const button=document.querySelector('[data-action="confirm-sell"]');button.click();button.click();});
  await page.locator('.collection-sale-receipt').waitFor();assert.equal(sales,1);assert.equal(coins,1010);assert.equal(inventory.normal,2);
  assert.ok((await page.locator('.collection-sale-receipt').innerText()).includes('با موفقیت فروخته شد'));
  await page.screenshot({path:`${output}/card-sale-receipt-${viewport.width}.png`});
  await click('card-detail');await preview();rejectPrice=true;await click('confirm-sell');
  await page.waitForFunction(()=>!document.querySelector('.card-sale-confirm'));
  assert.equal(coins,1010);assert.equal(inventory.normal,2);
  await preview();assert.ok((await page.locator('.card-sale-confirm').innerText()).includes('۱۵'));await click('cancel-sell');
  await page.locator('[data-action="card-detail-section"][data-value="upgrade"]').click();
  await page.locator('[data-action="ask-copy-fusion"][data-value="legend"]').click();await click('confirm-copy-fusion');
  await page.locator('.card-upgrade-reward').waitFor();
  assert.equal(upgrades,1);assert.equal(inventory.epic,0);
  assert.ok((await page.locator('.card-upgrade-reward').innerText()).includes('LEGEND'));
  assert.ok((await page.locator('.card-upgrade-reward [role="img"]').getAttribute('style')).includes('legend.svg'));
  const reward=await page.locator('.card-upgrade-reward').boundingBox();assert.ok(reward.y>=0&&reward.y+reward.height<=viewport.height);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.screenshot({path:`${output}/card-upgrade-reward-${viewport.width}.png`});
  assert.deepEqual(errors,[]);console.log(JSON.stringify({viewport:viewport.width,sales,upgrades,coins,passed:true}));await context.close();
 }
} finally {await browser.close();await new Promise(resolve=>server.close(resolve));}
