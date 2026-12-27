import assert from 'node:assert/strict';
const {chromium,request}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
import {buildPayload} from '../../src/features/modes/liveExamples.ts';
const base=process.env.TRUSTMEMORY_PREVIEW_URL||'http://127.0.0.1:5192';
const api=process.env.TRUSTMEMORY_TEST_API||'http://127.0.0.1:8015';
const client=await request.newContext({baseURL:api});
let alphaLesson=null;
const fixtures=await (await client.get('/api/v1/verification/fixtures')).json();
for(const [id,agent] of [['fixture_sqlite_orders_v1','agent_alpha'],['fixture_sqlite_orders_v1','agent_beta'],['fixture_sqlite_write_v1','agent_beta'],['fixture_sqlite_orders_holdout_v1','agent_beta']]){
 const fixture=fixtures.find(x=>x.fixture_id===id);assert.ok(fixture);
 const payload=buildPayload('mode2',fixture,'create_index','Test evidence-bounded knowledge transfer on this registered workload.',agent);
 if(agent==='agent_beta')payload.execution_policy={publish_candidate:false,request_verification:false};
 const response=await client.post('/api/v1/modes/solve-and-verify',{data:payload});assert.equal(response.status(),200);const result=await response.json();assert.equal(result.failure,null,JSON.stringify(result.failure));if(agent==='agent_alpha')alphaLesson=result.candidate;
}
const traces=await (await client.get('/api/v1/transfer/decisions?limit=200')).json();assert.ok(traces.some(x=>x.final_decision==='DIRECT_TRANSFER'));assert.ok(traces.some(x=>x.final_decision==='ABSTAIN'));assert.ok(traces.some(x=>x.initial_decision==='PROBE_REQUIRED'));
const browser=await chromium.launch({headless:true});
try{
 for(const width of [320,390,768,1024,1440,1920]){
 const page=await browser.newPage({viewport:{width,height:900}});let posts=0;const errors=[];
 page.on('pageerror',e=>errors.push(e.message));page.on('request',r=>{if(r.method()==='POST')posts++});
 await page.route('**/api/v1/**',async route=>{const url=new URL(route.request().url());await route.fulfill({response:await route.fetch({url:api+url.pathname+url.search})})});
 await page.goto(base+'/?page=transfer');await page.getByRole('heading',{name:'Why was knowledge shared?'}).waitFor();await page.getByLabel('Find a task, agent or decision').fill('DIRECT_TRANSFER');await page.getByText('DIRECT TRANSFER',{exact:true}).first().waitFor();
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+2),true);
 await page.getByRole('button',{name:'Start interface tour'}).click();await page.getByRole('heading',{name:'Follow the transfer decision'}).waitFor();await page.getByRole('button',{name:'Finish',exact:true}).click();
 await page.getByRole('button',{name:'Recorded replay',exact:true}).click();await page.getByRole('button',{name:'Open recorded SQLite example'}).click();await page.getByText('Recorded deterministic provider · real isolated SQLite experiments',{exact:true}).waitFor();
 await page.getByRole('button',{name:'Beta applies',exact:true}).click();await page.getByText('DIRECT TRANSFER',{exact:true}).first().waitFor();
 await page.getByRole('button',{name:'Wrong workload',exact:true}).click();await page.getByText('Transfer was declined. Reusable lesson instructions are withheld from this panel.',{exact:true}).first().waitFor();
 await page.getByLabel('Experiment artifacts').setInputFiles({name:'invalid.json',mimeType:'application/json',buffer:Buffer.from(JSON.stringify({decisions:[{trace_id:'invalid'}]}))});await page.getByRole('alert').filter({hasText:'do not match the backend schema'}).waitFor();assert.equal(posts,0);assert.deepEqual(errors,[]);assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+2),true,'Replay overflow '+width);
 if(width===1440||width===390)await page.screenshot({path:`/tmp/trustmemory-transfer-${width}.png`,fullPage:true});
 await page.goto(base+'/?page=evaluation');await page.getByText('Population and transfer-safety research',{exact:true}).click();await page.getByRole('heading',{name:'Eight-scenario transfer-safety study'}).waitFor();assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+2),true,'Research overflow '+width);assert.deepEqual(errors,[]);
 console.log('Transfer, replay, Help, research, no unauthorized writes passed',width);await page.unrouteAll({behavior:'wait'});await page.close();
 }
 const review=await browser.newPage({viewport:{width:1440,height:900}});let deny=true;
 await review.route('**/api/v1/**',async route=>{const url=new URL(route.request().url());if(url.pathname.endsWith('/transfer/revoke')&&route.request().method()==='POST'&&deny){deny=false;await route.fulfill({status:403,contentType:'application/json',body:JSON.stringify({error:{code:'FORBIDDEN',message:'Curator credentials required'}})});return}await route.fulfill({response:await route.fetch({url:api+url.pathname+url.search})})});
 assert.ok(alphaLesson);await review.goto(base+'/knowledge.html#lesson='+encodeURIComponent(alphaLesson.lesson_id)+'&v='+alphaLesson.version);
 await review.getByText('Verified applicability boundary · version '+alphaLesson.version,{exact:true}).click();await review.getByText('Curator recovery controls',{exact:true}).click();
 await review.getByLabel('Reason for revocation').fill('Isolated browser-test lesson revoked to verify recovery.');
 await review.getByRole('button',{name:'Revoke this lesson version',exact:true}).click();await review.getByRole('alert').filter({hasText:'Curator credentials required'}).waitFor();
 assert.equal(await review.getByRole('heading',{name:/Recovery complete/}).count(),0);
 await review.getByRole('button',{name:'Revoke this lesson version',exact:true}).click();await review.getByRole('heading',{name:/Recovery complete/}).waitFor();
 const lineage=await (await client.get('/api/v1/transfer/lineage/'+alphaLesson.lesson_id)).json();assert.ok(lineage.revoked_versions.length>0);
 console.log('Permission failure and actual isolated curator recovery passed');
}finally{for(const context of browser.contexts()){for(const page of context.pages())await page.unrouteAll({behavior:'wait'})}await browser.close();await client.dispose()}
