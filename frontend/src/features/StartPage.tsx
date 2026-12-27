import {useEffect,useState} from 'react';
import {AgentFlow} from '../components/shared/AgentFlow';
import {apiKeyStore,memoryApi} from './memory/api';
import type {LessonHit} from './memory/types';
export function StartPage(){
 const [recent,setRecent]=useState<LessonHit[]>([]);
 useEffect(()=>{const key=apiKeyStore.get();if(!key)return;memoryApi(key).explore({q:'',lifecycleStatus:'VERIFIED',memoryTier:'',limit:1,offset:0}).then(x=>setRecent(x.lessons)).catch(()=>{})},[]);
 return <div className="start-page"><section className="start-hero"><div className="start-copy"><h1>Teach one agent.<br/>Help the next.</h1><p>Test a database fix. Share only what holds up.</p><div className="start-actions"><a className="pill-primary" href="/?tour=1">Start a guided session</a><a className="button-secondary" href="/?page=agents">Run my own experiment</a></div></div><img className="learning-illustration" src="/learning-illustration.png" width="1536" height="1024" alt="A woman working at a laptop beside a database and checklist"/></section>
 <section className="start-flow" aria-label="How collective learning works"><div className="section-rule"><span/><h2>Discover → Test → Share</h2><span/></div><AgentFlow/></section>
 <section className="start-example"><h2>Try a 2-minute example</h2><a className="example-link" href="/?page=agents&fixture=fixture_sqlite_orders_v1"><svg viewBox="0 0 32 36" aria-hidden="true"><ellipse cx="16" cy="8" rx="12" ry="5"/><path d="M4 8v20c0 7 24 7 24 0V8M4 18c0 7 24 7 24 0"/></svg><strong>Slow customer lookup</strong><span>SQLite · Read-heavy</span><b className="example-action">Try this example <span>→</span></b></a></section>
 <section className="start-recent"><h2>Shared knowledge</h2><a className="text-link" href="/?page=transfer">Follow a lesson through the transfer gate →</a>{recent.length?<a href={'/knowledge.html#lesson='+encodeURIComponent(recent[0].record.lesson_id)}><strong>{recent[0].record.draft.title}</strong><span>Verified · v{recent[0].record.version}</span><b>Open lesson →</b></a>:<p>Your first verified lesson will appear here. <a href="/?page=session">Watch the isolated demonstration →</a></p>}</section></div>
}
