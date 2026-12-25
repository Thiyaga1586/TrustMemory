// Explicit integration entry point. Requires running live backend and frontend.
// Use local Playwright package or set PLAYWRIGHT_MODULE to an installed absolute entry path.
import assert from 'node:assert/strict';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const base=process.env.TRUSTMEMORY_PREVIEW_URL||'http://127.0.0.1:5177';
const browser=await chromium.launch({headless:true,...(process.env.CHROME_EXECUTABLE?{executablePath:process.env.CHROME_EXECUTABLE}:{})});
try{
 const page=await browser.newPage({viewport:{width:1440,height:900}});const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(base);await page.getByRole('heading',{name:'One discovery. A smarter team.'}).waitFor();
 for(const [route,heading] of [['/?page=agents','Give your agents a problem.'],['/knowledge.html','Find what your team has learned.'],['/?page=verify','Does the fix hold up?'],['/conflicts.html','Two lessons. One decision.'],['/?page=evaluation','What changed when agents shared?']]){await page.goto(base+route);await page.getByRole('heading',{name:heading,exact:true}).waitFor();assert.equal(await page.getByRole('navigation',{name:'Main navigation'}).getByRole('link').count(),6)}
 await page.goto(base+'/?page=verify');await page.getByLabel('Database fixture').selectOption('fixture_sqlite_orders_v1');await page.getByRole('button',{name:'Test this fix →'}).click();await page.getByText('Recorded outcome',{exact:true}).waitFor({timeout:30000});await page.getByRole('heading',{name:'Experiment evidence'}).waitFor();await page.getByRole('heading',{name:/^verified$/i}).waitFor();
 await page.goto(base+'/?page=session');await page.getByRole('button',{name:'Run session →'}).click();await page.getByRole('button',{name:'Start new session'}).waitFor({timeout:60000});await page.getByRole('button',{name:'Pause',exact:true}).click();await page.getByRole('button',{name:'Replay',exact:true}).click();
 await page.setViewportSize({width:390,height:844});for(const route of ['/','/?page=verify','/knowledge.html','/conflicts.html','/?page=evaluation']){await page.goto(base+route);await page.waitForLoadState('domcontentloaded');const overflow=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+2);assert.equal(overflow,false,`Horizontal page overflow on ${route}`)}
 assert.deepEqual(errors,[]);console.log('Desktop navigation, real verification, guided session and mobile layout passed');
}finally{await browser.close()}
