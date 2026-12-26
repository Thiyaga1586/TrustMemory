import {useEffect,useState} from 'react';
import {api,type HealthResponse,type DependenciesResponse} from './api';
import {SiteNav} from './components/shared/SiteNav';
import {DependenciesPanel} from './components/shared/DependenciesPanel';
import {AgentsWorkspace} from './features/agents/AgentsWorkspace';
import {LiveWorkbench} from './features/modes/LiveWorkbench';
import {GuidedSession} from './features/GuidedSession';
import {Evaluation} from './features/Evaluation';
import {apiKeyStore} from './features/memory/api';
import {ApiKeyPanel} from './features/memory/ApiKeyPanel';
import {StartPage} from './features/StartPage';
import './experience.css';
import './butter-ui.css';
export default function App(){const page=new URLSearchParams(location.search).get('page')??'overview';const [health,setHealth]=useState<HealthResponse|null>(null),[deps,setDeps]=useState<DependenciesResponse|null>(null),[key,setKey]=useState(apiKeyStore.get()),[refresh,setRefresh]=useState(0);useEffect(()=>{api.health().then(setHealth).catch(()=>{});api.dependencies().then(setDeps).catch(()=>{})},[refresh]);return <div className="experience"><SiteNav current={page}/><main id="main-content" className="site-main" key={refresh}>{page==='overview'?<StartPage/>:page==='session'?<GuidedSession/>:page==='agents'?<><LiveWorkbench initialMode="mode2" agentWorkspace/><details className="technical-detail"><summary>Agent registry and administration</summary><AgentsWorkspace onOpenMode={()=>{location.href='/?page=verify'}}/></details></>:page==='verify'?<LiveWorkbench/>:page==='evaluation'?<Evaluation/>:<StartPage/>}</main><footer className="site-footer"><span>{health?`${health.provider_mode==='FAKE'?'Deterministic model provider':'Live model provider'} · ${deps?.dependencies?.find(x=>x.dependency==='verification')?.mode??'unknown'} verifier`:'Backend status unavailable'}</span><details><summary>Connection & permissions</summary><ApiKeyPanel apiKey={key} highlight={false} onSave={v=>{apiKeyStore.set(v);setKey(v);setRefresh(r=>r+1)}}/><DependenciesPanel dependencies={deps}/></details></footer></div>}
