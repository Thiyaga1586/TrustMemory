import {useEffect,useLayoutEffect,useRef,useState} from 'react';
type Step={area:string;path:string;target:string;title:string;body:string};
const steps:Step[]=[
 {area:'Start',path:'/',target:'.start-actions',title:'A clear place to start',body:'Start introduces the learning flow. Start a guided session walks through all six areas. Run my own experiment opens Workspace. This help tour explains only the current page.'},
 {area:'Workspace',path:'/?page=agents',target:'[data-tour="mode"]',title:'Choose how to begin',body:'Workspace is where agents solve tasks. Solve & verify runs an agent, Test a lesson checks a supplied lesson, and Check a runbook asks Gamma for a review.'},
 {area:'Workspace',path:'/?page=agents',target:'[data-tour="examples"]',title:'Pick a problem',body:'Choose Slow query, Stale statistics, Temporary lock or Repeated reads. Each example uses a registered SQLite fixture.'},
 {area:'Workspace',path:'/?page=agents',target:'[data-tour="task"]',title:'Describe your task',body:'Edit the task, choose an agent, or open advanced settings for fixtures and JSON. The backend validates every executable action.'},
 {area:'Workspace',path:'/?page=agents',target:'[data-tour="run"]',title:'Run, then review',body:'Run experiment starts real work. Afterwards, Review shows the outcome, Evidence shows measurements, and eligible lessons can be tried with Beta. This tour does not press Run.'},
 {area:'Knowledge',path:'/knowledge.html',target:'.memory-filters',title:'Find shared knowledge',body:'Knowledge is your lesson library. Search by problem and filter by status, database or workload. Verified lessons are shown by default.'},
 {area:'Knowledge',path:'/knowledge.html',target:'.memory-workspace',title:'Inspect a lesson before reuse',body:'Select a lesson to inspect its scope, claims, evidence and history. Eligible lessons offer a Beta continuation. An empty library means no matching lessons are available.'},
 {area:'Verification',path:'/?page=verify',target:'[data-tour="mode"]',title:'Test a lesson independently',body:'Verification is the lab for all three modes. Test a lesson accepts a draft, text or trace. Check a runbook compares it with a curated reference.'},
 {area:'Verification',path:'/?page=verify',target:'.ux-advanced',title:'Keep the evidence accessible',body:'Advanced settings retain fixture and typed-action controls. After a run, Summary, Evidence, Run history and Raw data explain the result. Review and quarantine are valid outcomes.'},
 {area:'Conflicts',path:'/conflicts.html',target:'.memory-filters',title:'Find disagreements',body:'Conflicts collects lessons that may disagree. Filter by status, type or severity to choose what needs attention.'},
 {area:'Conflicts',path:'/conflicts.html',target:'.memory-workspace',title:'Compare before resolving',body:'Select a conflict to compare lesson versions, inspect evidence and read the audit trail. Review, resolve, dismiss and reopen follow your permissions. The tour applies no resolution.'},
 {area:'Evaluation',path:'/?page=evaluation',target:'.eval-header',title:'Measure the team’s results',body:'Evaluation compares no sharing, unchecked sharing and TrustMemory. Run benchmark starts an experiment. This tour only explains the control.'},
 {area:'Evaluation',path:'/?page=evaluation',target:'.eval-history',title:'Open a recorded experiment',body:'Choose a recorded run and load its report. Read its provider and configuration labels to distinguish deterministic experiments from live-model evaluation.'},
 {area:'Evaluation',path:'/?page=evaluation',target:'.eval-tabs',title:'Inspect results and exports',body:'Summary explains outcomes, Learning curves shows progress, Cases exposes individual decisions, and Configuration records limitations. Downloads are below the report. Help explains the current page. Start a guided session begins the complete tour.'},
 {area:'Demonstration',path:'/?page=session',target:'.step-rail',title:'Replay the isolated demonstration',body:'Run session creates a real isolated SQLite demonstration with a deterministic provider. Pause, Replay, Back and Next inspect the completed history. Skip demonstration returns to Workspace.'},
 {area:'Transfer',path:'/?page=transfer',target:'.transfer-console',title:'Follow the transfer decision',body:'Live records explain matched, mismatched and unknown conditions. Recorded replay reads imported experiment artifacts and makes no model requests. Expand a decision for evidence and delivery history.'},
];
const KEY='trustmemory.interface-tour.v3';
const pageKey=(url:string)=>{const u=new URL(url,location.origin);return u.pathname+'?'+(u.searchParams.get('page')||'overview')};
function readIndex(){try{const x=JSON.parse(sessionStorage.getItem(KEY)||'null');return x?.active===true&&Number.isInteger(x.index)&&x.index>=0&&x.index<steps.length?x.index:null}catch{return null}}
function save(index:number,scope:string){try{sessionStorage.setItem(KEY,JSON.stringify({active:true,index,scope}))}catch{}}
export function InterfaceTour(){
 const [active,setActive]=useState(false),[index,setIndex]=useState(0),[rect,setRect]=useState<DOMRect|null>(null);
 const [popoverHeight,setPopoverHeight]=useState(400);
 const [scope,setScope]=useState('all');
 const scopeRef=useRef('all');
 const indices=steps.map((step,i)=>({step,i})).filter(({step})=>scope==='all'?!['Demonstration','Transfer'].includes(step.area):pageKey(step.path)===scope).map(({i})=>i);
 const position=indices.indexOf(index);
 const card=useRef<HTMLDivElement>(null),previous=useRef<HTMLElement|null>(null);
 function move(next:number){save(next,scopeRef.current);setRect(null);if(pageKey(steps[next].path)!==pageKey(location.href)){window.dispatchEvent(new Event('trustmemory:tour-leave'));location.assign(steps[next].path);return}setIndex(next);setActive(true)}
 function start(){previous.current=document.activeElement as HTMLElement;const current=pageKey(location.href);const local=steps.findIndex(step=>pageKey(step.path)===current);scopeRef.current=current;setScope(current);if(local>=0)move(local)}
 function startFull(){previous.current=document.activeElement as HTMLElement;scopeRef.current='all';setScope('all');move(0)}
 function close(){setActive(false);setRect(null);try{sessionStorage.removeItem(KEY);localStorage.setItem('trustmemory.tour.complete','true')}catch{}const url=new URL(location.href);if(url.searchParams.has('tour')){url.searchParams.delete('tour');history.replaceState(null,'',url)}previous.current?.isConnected?previous.current.focus():document.querySelector<HTMLElement>('.help-button')?.focus()}
 useEffect(()=>{
  window.addEventListener('trustmemory:tour',start);
  const saved=readIndex(),auto=new URLSearchParams(location.search).get('tour')==='1';
  if(saved!==null){try{const stored=JSON.parse(sessionStorage.getItem(KEY)||'{}');scopeRef.current=stored.scope||'all';setScope(scopeRef.current)}catch{}move(saved)}else if(auto){startFull()}
  return()=>window.removeEventListener('trustmemory:tour',start)
 },[]);
 useEffect(()=>{
  if(!active)return;
  let element:HTMLElement|null=null;
  const update=()=>{const preferred=document.querySelector<HTMLElement>(steps[index].target);element=preferred&&preferred.getBoundingClientRect().width>0?preferred:document.querySelector<HTMLElement>('#main-content');if(element)setRect(element.getBoundingClientRect())};
  update();
  const el=element as HTMLElement|null;
  el?.scrollIntoView({block:innerWidth<700?'start':'center',behavior:'instant'});
  update();
  const resize=new ResizeObserver(update);if(el)resize.observe(el);
  const mutations=new MutationObserver(update);const main=document.querySelector('#main-content');if(main)mutations.observe(main,{childList:true,subtree:true});
  window.addEventListener('resize',update);window.addEventListener('scroll',update,true);
  const timer=setTimeout(()=>card.current?.querySelector<HTMLButtonElement>('[data-next]')?.focus(),70);
  function key(e:KeyboardEvent){if(e.key==='Escape'){e.preventDefault();close()}if(e.key==='Tab'){const buttons=Array.from(card.current?.querySelectorAll<HTMLButtonElement>('button')??[]).filter(b=>!b.disabled);const first=buttons[0],last=buttons[buttons.length-1];if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus()}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus()}}}
  document.addEventListener('keydown',key);
  return()=>{resize.disconnect();mutations.disconnect();clearTimeout(timer);window.removeEventListener('resize',update);window.removeEventListener('scroll',update,true);document.removeEventListener('keydown',key)}
 },[active,index]);
 useLayoutEffect(()=>{if(!active||!card.current)return;setPopoverHeight(card.current.offsetHeight);const observer=new ResizeObserver(()=>setPopoverHeight(card.current?.offsetHeight??400));observer.observe(card.current);return()=>observer.disconnect()},[active,index,!!rect]);
 if(!active||!rect)return null;
 const width=Math.min(350,innerWidth-32),left=Math.min(Math.max(16,rect.right+18),innerWidth-width-16),top=Math.max(16,Math.min(rect.top,innerHeight-popoverHeight-16));
 return <div className="interface-tour"><div className="tour-focus" aria-hidden="true" style={{left:Math.max(4,rect.left-6),top:rect.top-6,width:Math.min(rect.width+12,innerWidth-8),height:Math.min(rect.height+12,innerHeight-16)}}/><div className="tour-popover" ref={card} role="dialog" aria-modal="true" aria-labelledby="tour-title" style={{left,top,width}}><div className="tour-top"><span>Step {position+1} of {indices.length} · {steps[index].area}</span><button aria-label="Close guided tour" onClick={close}>×</button></div><p className="tour-route" aria-label="Tour sections">{(scope==='all'?['Start','Workspace','Knowledge','Verification','Conflicts','Evaluation']:[steps[index].area]).map(area=><span key={area} aria-current={area===steps[index].area?'step':undefined}>{area}</span>)}</p><h2 id="tour-title">{steps[index].title}</h2><p>{steps[index].body}</p><div className="tour-actions"><button className="text-link" disabled={position<=0} onClick={()=>move(indices[position-1])}>Back</button><button className="text-link" onClick={close}>Skip tour</button><button className="pill-primary" data-next onClick={()=>position===indices.length-1?close():move(indices[position+1])}>{position===indices.length-1?'Finish':'Next →'}</button></div></div></div>
}
