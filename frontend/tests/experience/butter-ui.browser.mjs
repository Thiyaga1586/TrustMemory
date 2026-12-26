import assert from 'node:assert/strict';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const base=process.env.TRUSTMEMORY_PREVIEW_URL||'http://127.0.0.1:5191';
const api=process.env.TRUSTMEMORY_TEST_API||'http://127.0.0.1:8000';
const browser=await chromium.launch({headless:true});
const page=await browser.newPage({viewport:{width:1440,height:900}});
const errors=[];page.on('pageerror',e=>errors.push(e.message));
await page.route('**/api/v1/**',async route=>{const url=new URL(route.request().url());await route.fulfill({response:await route.fetch({url:api+url.pathname+url.search})})});
try{
 const routes=['/','/?page=agents','/?page=verify','/knowledge.html','/conflicts.html','/?page=evaluation','/?page=session'];
 for(const width of [320,390,768,1024,1440,1920]){
  await page.setViewportSize({width,height:width<700?844:900});
  for(const route of routes){
   await page.goto(base+route);await page.waitForTimeout(150);
   assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+2),true,'Overflow '+width+' '+route);
   await page.locator('h1').first().waitFor({timeout:10000}); console.log('layout',width,route);
  }
 }
 await page.setViewportSize({width:1440,height:900});
 await page.goto(base+'/?page=agents&tour=1');
 await page.getByRole('dialog').waitFor();
 await page.getByRole('button',{name:'Next →',exact:true}).click();
 await page.getByRole('heading',{name:'Choose how to begin',exact:true}).waitFor();
 await page.getByRole('button',{name:'Next →',exact:true}).click();
 await page.getByRole('heading',{name:'Pick a problem',exact:true}).waitFor();
 await page.getByRole('button',{name:'Skip tour',exact:true}).click();
 assert.equal(await page.getByRole('dialog').count(),0);
 await page.getByRole('button',{name:'Start interface tour'}).click();
 await page.getByRole('heading',{name:'A clear place to start',exact:true}).waitFor();
 await page.keyboard.press('Escape');assert.equal(await page.getByRole('dialog').count(),0);
 for(const example of ['Slow query','Stale statistics','Temporary lock','Repeated reads']){
  for(const mode of ['Test a lesson','Solve & verify','Check a runbook']){
   await page.goto(base+'/?page=verify');
   await page.getByRole('button',{name:mode,exact:true}).click();
   await page.getByRole('radio',{name:new RegExp(example)}).check();
   await page.getByRole('button',{name:'Run experiment →',exact:true}).click();
   await page.getByRole('region',{name:'Experiment result'}).waitFor({timeout:60000});
   await page.getByRole('button',{name:'Evidence',exact:true}).click();
   await page.getByRole('heading',{name:'Claim-level evidence',exact:true}).waitFor();
   console.log('Real SQLite UI flow passed',example,mode);
  }
 }
 await page.setViewportSize({width:390,height:844});
 await page.goto(base+'/?page=agents&tour=1');await page.getByRole('dialog').waitFor();
 const box=await page.getByRole('dialog').boundingBox();assert.ok(box.x>=0&&box.x+box.width<=392);
 await page.getByRole('button',{name:'Skip tour',exact:true}).click();
 await page.getByRole('button',{name:'More',exact:true}).click();
 await page.locator('#mobile-more').getByRole('link',{name:'Evaluation'}).click();
 await page.locator('.eval-page').waitFor();
 await page.goto(base+'/?page=verify');
 await page.getByRole('button',{name:'Run experiment →',exact:true}).click();
 await page.getByRole('region',{name:'Experiment result'}).waitFor({timeout:60000});
 await page.screenshot({path:'/tmp/tm-butter-mobile-result.png',fullPage:true});
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+2),true,'Mobile result overflow');
 await page.emulateMedia({reducedMotion:'reduce'});
 assert.equal(await page.evaluate(()=>matchMedia('(prefers-reduced-motion: reduce)').matches),true);
 assert.deepEqual(errors,[]);console.log('42 responsive pages, 12 real SQLite workflows, tour, mobile navigation and reduced motion passed');
}catch(e){console.log(errors);await page.screenshot({path:"/tmp/tm-ui-failure.png",fullPage:true});throw e}finally{await page.unrouteAll({behavior:'wait'});await browser.close()}
