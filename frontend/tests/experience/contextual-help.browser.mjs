import assert from 'node:assert/strict';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const base=process.env.TRUSTMEMORY_PREVIEW_URL||'http://127.0.0.1:5191';
const browser=await chromium.launch({headless:true});
try{
 for(const width of [1440,390]){
 const page=await browser.newPage({viewport:{width,height:900}});const errors=[];let posts=0;
 page.on('pageerror',e=>errors.push(e.message));page.on('request',r=>{if(r.method()==='POST')posts++});
 for(const [route,title,count] of [['/','A clear place to start',1],['/?page=agents','Choose how to begin',4],['/knowledge.html','Find shared knowledge',2],['/?page=verify','Test a lesson independently',2],['/conflicts.html','Find disagreements',2],['/?page=evaluation','Measure the team’s results',3]]){
  await page.goto(base+route);await page.locator('h1').first().waitFor();const before=page.url();
  await page.getByRole('button',{name:'Start interface tour'}).click();
  await page.getByRole('heading',{name:title,exact:true}).waitFor();
  for(let i=0;i<count;i++){
   const dialog=page.getByRole('dialog');assert.ok((await dialog.locator('.tour-top').innerText()).includes('Step '+(i+1)+' of '+count));assert.equal(page.url(),before);
   await dialog.getByRole('button',{name:i===count-1?'Finish':'Next →',exact:true}).click();
  }
  assert.equal(await page.getByRole('dialog').count(),0);
 }
 assert.equal(posts,0,'Help must not execute tasks or resolutions');
 await page.goto(base+'/knowledge.html');const list=page.getByRole('list',{name:'Search results'});
 await list.waitFor();assert.equal(await list.locator('.memory-result-description').count(),0);
 const first=list.getByRole('button').first();assert.equal(await first.getAttribute('aria-expanded'),'false');
 await first.click();await page.getByRole('region',{name:'Lesson details'}).waitFor();
 assert.equal(await first.getAttribute('aria-expanded'),'true');await first.click();
 assert.equal(await page.getByRole('region',{name:'Lesson details'}).count(),0);
 await page.goto(base+'/conflicts.html');await page.getByRole('region',{name:'Filter conflicts'}).waitFor();
 const controls=page.getByRole('region',{name:'Filter conflicts'}).locator('select');assert.equal(await controls.count(),4);
 const boxes=await controls.evaluateAll(items=>items.map(el=>({top:el.getBoundingClientRect().top,height:el.getBoundingClientRect().height})));
 assert.ok(boxes.every(x=>x.height>=44));
 if(width>700)assert.ok(Math.max(...boxes.map(x=>x.top))-Math.min(...boxes.map(x=>x.top))<2);
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+2),true);
 await page.screenshot({path:'/tmp/tm-conflicts-'+width+'.png',fullPage:true});
 assert.deepEqual(errors,[]);await page.close();console.log('Page-only Help, compact lesson expansion and aligned conflicts passed at',width);
 }
 const page=await browser.newPage({viewport:{width:1440,height:900}});
 await page.goto(base+'/');await page.locator('.flow-playing').waitFor();
 await page.getByRole('button',{name:'Replay learning flow animation'}).click();
 const firstOffset=await page.locator('.flow-link-0').evaluate(el=>getComputedStyle(el).strokeDashoffset);
 await page.waitForTimeout(3500);
 const finalOffset=await page.locator('.flow-link-0').evaluate(el=>getComputedStyle(el).strokeDashoffset);
 assert.notEqual(firstOffset,finalOffset);assert.equal(parseFloat(finalOffset),0);
 await page.goto(base+'/?page=agents');await page.locator('.flow-compact.flow-illustration .flow-playing').waitFor();
 await page.getByRole('button',{name:'Replay learning flow animation'}).click();
 assert.ok(await page.locator('.flow-compact .flow-node').count()===4);
 await page.emulateMedia({reducedMotion:'reduce'});
 assert.equal(await page.locator('.flow-link-0').evaluate(el=>getComputedStyle(el).animationName),'none');
 assert.equal(await page.locator('.flow-link-0').evaluate(el=>parseFloat(getComputedStyle(el).strokeDashoffset)),0);
 console.log('Start/workspace sequential animation, replay and reduced motion passed');await page.close();
}finally{await browser.close()}
