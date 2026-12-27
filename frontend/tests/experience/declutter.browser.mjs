import assert from 'node:assert/strict';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const base=process.env.TRUSTMEMORY_PREVIEW_URL||'http://127.0.0.1:5191';
const b=await chromium.launch({headless:true});
for(const width of [320,390,1440]){
 const p=await b.newPage({viewport:{width,height:900}});
 for(const route of ['/','/?page=agents','/knowledge.html','/conflicts.html']){
 await p.goto(base+route);await p.locator('h1').first().waitFor();
 assert.equal(await p.locator('footer').count(),0);
 assert.equal(await p.getByText('Verified lessons are shown by default.',{exact:false}).count(),0);
 await p.getByRole('button',{name:'Connection settings',exact:true}).click();
 const panel=p.getByRole('region',{name:'Connection settings'});await panel.waitFor();
 await panel.getByText('Inspect backend connections',{exact:true}).focus();await p.keyboard.press('Escape');assert.equal(await panel.count(),0);
 assert.equal(await p.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+2),true);
 }
 await p.goto(base+'/?page=verify');await p.locator('h1').first().waitFor();
 await p.getByText('Edit settings and advanced JSON',{exact:true}).click();
 await p.getByLabel('Model routing').selectOption('local');assert.equal(await p.getByLabel('Model routing').inputValue(),'local');
 console.log('clutter, settings, local selection passed',width);await p.close();
}
await b.close();
