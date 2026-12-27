import {TransferConsole} from './features/transfer/TransferConsole';
import {SiteNav} from './components/shared/SiteNav';
import {AgentsWorkspace} from './features/agents/AgentsWorkspace';
import {LiveWorkbench} from './features/modes/LiveWorkbench';
import {GuidedSession} from './features/GuidedSession';
import {Evaluation} from './features/Evaluation';
import {StartPage} from './features/StartPage';
import './experience.css';
import './butter-ui.css';
export default function App(){const page=new URLSearchParams(location.search).get('page')??'overview';return <div className="experience"><SiteNav current={page==='transfer'?'agents':page}/><main id="main-content" className="site-main">{page==='overview'?<StartPage/>:page==='session'?<GuidedSession/>:page==='transfer'?<TransferConsole/>:page==='agents'?<><a className="text-link" href="/?page=transfer">Inspect knowledge transfer →</a><LiveWorkbench initialMode="mode2" agentWorkspace/><details className="technical-detail"><summary>Agent registry and administration</summary><AgentsWorkspace onOpenMode={()=>{location.href='/?page=verify'}}/></details></>:page==='verify'?<LiveWorkbench/>:page==='evaluation'?<Evaluation/>:<StartPage/>}</main></div>}
