// Optional real local inference. Run only after the regular deterministic suite.
import assert from 'node:assert/strict';
import {mkdir,writeFile} from 'node:fs/promises';
const {chromium}=await import(process.env.PLAYWRIGHT_MODULE||'playwright');
const base=process.env.TRUSTMEMORY_PREVIEW_URL||'http://127.0.0.1:5192';
const browser=await chromium.launch({headless:true});
try {
 const page=await browser.newPage({viewport:{width:1440,height:900}});
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(base+'/?page=verify');
 await page.getByRole('button',{name:'Solve & verify',exact:true}).click();
 await page.getByRole('radio',{name:/Slow query/}).check();
 await page.getByText('Edit settings and advanced JSON',{exact:true}).click();
 await page.getByLabel('Model routing').selectOption('local');
 const start=performance.now();
 const result=page.waitForResponse(r=>r.url().includes('/api/v1/modes/solve-and-verify')&&r.request().method()==='POST',{timeout:360000});
 await page.getByRole('button',{name:'Run experiment →',exact:true}).click();
 const response=await result;assert.equal(response.status(),200);
 const data=await response.json();
 assert.equal(data.failure,null,JSON.stringify(data.failure));
 assert.equal(data.simulated,false);
 assert.equal(data.agent_run.model_metadata.provider,'ollama');
 assert.equal(data.agent_run.model_metadata.model_id,'qwen3.5:9b');
 assert.equal(data.agent_run.action_requests[0].action_id,'create_index');
 assert.ok(data.verification_report);
 await page.getByRole('region',{name:'Experiment result'}).waitFor();
 await page.getByRole('button',{name:'Evidence',exact:true}).click();
 assert.deepEqual(errors,[]);
 const seconds=+( (performance.now()-start)/1000 ).toFixed(2);
 const output=process.env.OLLAMA_BROWSER_OUTPUT;
 if(output){await mkdir(output,{recursive:true});await writeFile(output+'/create_index_mode2.json',JSON.stringify(data,null,2));}
 await page.screenshot({path:'/tmp/trustmemory-ollama-live-result.png',fullPage:true});
 console.log(JSON.stringify({passed:true,provider:'ollama',model:'qwen3.5:9b',lifecycle:data.lifecycle_status,seconds}));
} finally {await browser.close()}
