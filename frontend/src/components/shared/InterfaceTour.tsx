import {useEffect,useRef,useState} from 'react';
type Step={target:string;title:string;body:string};
const steps:Step[]=[
 {target:'mode',title:'Choose how to begin',body:'Solve a problem, test a lesson you already have, or check it against a curated runbook.'},
 {target:'examples',title:'Pick a problem',body:'Start with Slow query. Each example selects a real SQLite fixture. You can try the other fixes later.'},
 {target:'task',title:'Describe your task',body:'Keep the example or describe your own problem. Advanced settings keep the full fixture and agent controls available.'},
 {target:'run',title:'Run the experiment',body:'This sends your task to the backend. Wait for the returned result before drawing a conclusion.'},
 {target:'result',title:'Read the outcome first',body:'The summary explains what was supported, what needs review and whether memory applied the report.'},
 {target:'evidence',title:'Inspect the evidence',body:'Open measurements, claim assessments and recorded history whenever you need the technical detail.'},
 {target:'share',title:'Continue with another agent',body:'Eligible knowledge can be used by Beta. A suggested recommendation and an applied memory status are shown separately.'},
 {target:'main-nav',title:'Your team’s learning stays connected',body:'Knowledge holds shared lessons, Conflicts reviews disagreements, and Evaluation compares measured outcomes.'},
];
export function InterfaceTour(){
 const [active,setActive]=useState(false),[index,setIndex]=useState(0),[available,setAvailable]=useState<Step[]>([]),[rect,setRect]=useState<DOMRect|null>(null);
 const card=useRef<HTMLDivElement>(null),previous=useRef<HTMLElement|null>(null);
 function start(){previous.current=document.activeElement as HTMLElement;const found=steps.filter(s=>{const el=document.querySelector('[data-tour="'+s.target+'"]');return el&&el.getBoundingClientRect().width>0});setAvailable(found);setIndex(0);setActive(found.length>0)}
 function close(){setActive(false);try{localStorage.setItem('trustmemory.tour.complete','true')}catch{}previous.current?.focus()}
 useEffect(()=>{window.addEventListener('trustmemory:tour',start);const auto=new URLSearchParams(location.search).get('tour')==='1';const timer=auto?setTimeout(start,450):undefined;return()=>{window.removeEventListener('trustmemory:tour',start);clearTimeout(timer)}},[]);
 useEffect(()=>{
  if(!active)return;const el=document.querySelector<HTMLElement>('[data-tour="'+available[index]?.target+'"]');if(!el)return;
  el.scrollIntoView({block:innerWidth<700?'start':'center',behavior:'instant'});const update=()=>setRect(el.getBoundingClientRect());update();
  const resize=new ResizeObserver(update);resize.observe(el);window.addEventListener('resize',update);window.addEventListener('scroll',update,true);
  const timer=setTimeout(()=>card.current?.querySelector<HTMLButtonElement>('[data-next]')?.focus(),50);
  function key(e:KeyboardEvent){if(e.key==='Escape'){e.preventDefault();close()}if(e.key==='Tab'){const buttons=Array.from(card.current?.querySelectorAll<HTMLButtonElement>('button')??[]).filter(b=>!b.disabled);if(!buttons.length)return;const first=buttons[0],last=buttons[buttons.length-1];if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus()}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first.focus()}}}
  document.addEventListener('keydown',key);return()=>{resize.disconnect();clearTimeout(timer);window.removeEventListener('resize',update);window.removeEventListener('scroll',update,true);document.removeEventListener('keydown',key)}
 },[active,index,available]);
 if(!active||!rect)return null;
 const width=Math.min(340,innerWidth-32),left=Math.min(Math.max(16,rect.right+18),innerWidth-width-16),top=Math.max(80,Math.min(rect.top,innerHeight-260));
 return <div className="interface-tour"><div className="tour-focus" aria-hidden="true" style={{left:Math.max(4,rect.left-6),top:rect.top-6,width:Math.min(rect.width+12,innerWidth-8),height:rect.height+12}}/><div className="tour-popover" ref={card} role="dialog" aria-modal="true" aria-labelledby="tour-title" style={{left,top,width}}><div className="tour-top"><span>Step {index+1} of {available.length}</span><button aria-label="Close guided tour" onClick={close}>×</button></div><h2 id="tour-title">{available[index].title}</h2><p>{available[index].body}</p><div className="tour-actions"><button className="text-link" disabled={index===0} onClick={()=>setIndex(index-1)}>Back</button><button className="text-link" onClick={close}>Skip tour</button><button className="pill-primary" data-next onClick={()=>index===available.length-1?close():setIndex(index+1)}>{index===available.length-1?'Finish':'Next →'}</button></div></div></div>
}
