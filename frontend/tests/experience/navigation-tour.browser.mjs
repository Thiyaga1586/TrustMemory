import assert from 'node:assert/strict';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const base=process.env.TRUSTMEMORY_PREVIEW_URL||'http://127.0.0.1:5191';
const browser=await chromium.launch({headless:true});
try{
 for(const width of [1440,390]){
  const page=await browser.newPage({viewport:{width,height:900}});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(base+'/?tour=1');
  const names=['A clear place to start','Choose how to begin','Pick a problem','Describe your task','Run, then review','Find shared knowledge','Inspect a lesson before reuse','Test a lesson independently','Keep the evidence accessible','Find disagreements','Compare before resolving','Measure the team’s results','Open a recorded experiment','Inspect results and exports'];
  const areas=new Set();
  for(let index=0;index<names.length;index++){
   await page.getByRole('heading',{name:names[index],exact:true}).waitFor({timeout:15000});
   const dialog=page.getByRole('dialog');
   const text=await dialog.locator('.tour-top').innerText();
   assert.ok(text.includes('Step '+(index+1)+' of 14'),text);
   areas.add(text.split('·')[1].trim().split('\n')[0]);
   const box=await dialog.boundingBox();assert.ok(box.x>=0&&box.x+box.width<=width+1&&box.y>=0&&box.y+box.height<=901, JSON.stringify({width,index,box}));
   if(index===3){await page.locator('[data-tour="task"] textarea').fill('Retain my task during the full navigation tour.');}
   if(index===5){
    await dialog.getByRole('button',{name:'Back',exact:true}).click();
    await page.getByRole('heading',{name:names[4],exact:true}).waitFor();
    assert.equal(await page.locator('[data-tour="task"] textarea').inputValue(),'Retain my task during the full navigation tour.');
    await page.getByRole('dialog').getByRole('button',{name:'Next →',exact:true}).click();
    await page.getByRole('heading',{name:names[5],exact:true}).waitFor();
    await page.reload();await page.getByRole('heading',{name:names[5],exact:true}).waitFor();
   }
   await page.getByRole('dialog').getByRole('button',{name:index===13?'Finish':'Next →',exact:true}).click();
  }
  assert.deepEqual([...areas],['Start','Workspace','Knowledge','Verification','Conflicts','Evaluation']);
  assert.equal(await page.getByRole('dialog').count(),0);
  await page.reload();assert.equal(await page.getByRole('dialog').count(),0);
  await page.getByRole('button',{name:'Start interface tour'}).click();
  await page.getByRole('heading',{name:'Measure the team’s results',exact:true}).waitFor();
  assert.ok(page.url().includes('page=evaluation'));
  await page.getByRole('button',{name:'Skip tour',exact:true}).click();
  await page.reload();assert.equal(await page.getByRole('dialog').count(),0);
  assert.deepEqual(errors,[]);console.log('Full six-area tour, back, saved task, refresh, finish and skip passed at',width);
  await page.close();
 }
}finally{await browser.close()}
