import {useEffect,useRef,useState} from 'react';
export function AgentFlow({compact=false,firstAgent='Alpha'}:{compact?:boolean;firstAgent?:string}){
 const [replay,setReplay]=useState(0),[visible,setVisible]=useState(false);const host=useRef<HTMLDivElement>(null);
 useEffect(()=>{const observer=new IntersectionObserver(entries=>{if(entries.some(e=>e.isIntersecting)){setVisible(true);observer.disconnect()}},{threshold:.2});if(host.current)observer.observe(host.current);return()=>observer.disconnect()},[]);
 return <div className={'flow-illustration '+(compact?'flow-compact':'')} ref={host}>
 <svg key={replay} className={'agent-flow '+(compact?'agent-flow-compact ':'')+(visible?'flow-playing':'')} viewBox="0 0 1000 150" role="img" aria-label={firstAgent+' proposes a lesson, verification tests it, memory admits it, and Beta can reuse it'}>
 <defs><marker id={'flow-arrow-'+(compact?'compact':'full')} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M1 1 9 5 1 9" fill="none" stroke="var(--primary)" strokeWidth="1.5"/></marker></defs>
 <g stroke="var(--primary)" strokeWidth="2" fill="none" markerEnd={'url(#flow-arrow-'+(compact?'compact':'full')+')'}>{['M172 75H287','M434 75H540','M707 75H822'].map((d,i)=><path key={d} className={'flow-link flow-link-'+i} pathLength="1" d={d}/>)}</g>
 <g className="flow-node flow-node-0"><circle cx="105" cy="75" r="65" fill="var(--accent-soft)" stroke="var(--primary)" strokeWidth="3"/><text x="105" y="77">{firstAgent}</text></g>
 <g className="flow-node flow-node-1"><path d="M360 10 425 75 360 140 295 75Z" fill="var(--canvas)" stroke="var(--primary)" strokeWidth="3"/><text x="360" y="77">Verify</text></g>
 <g className="flow-node flow-node-2"><g transform="translate(550 29)"><path d="M70 17C43-16 0 1 2 43c2 43 49 58 75 20l21-33" fill="none" stroke="var(--primary)" strokeWidth="12" strokeLinecap="round"/><path d="M63 75c27 33 72 16 70-25-1-43-49-56-73-20L40 60" fill="none" stroke="var(--accent)" strokeWidth="12" strokeLinecap="round"/></g><text x="617" y="78" fontSize="20">Memory</text></g>
 <g className="flow-node flow-node-3"><circle cx="890" cy="75" r="65" fill="var(--canvas)" stroke="var(--primary)" strokeWidth="3"/><text x="890" y="77">Beta</text></g></svg>
 <div className="flow-caption"><span>How knowledge moves</span><button type="button" onClick={()=>{setVisible(true);setReplay(replay+1)}} aria-label="Replay learning flow animation">Replay <span aria-hidden="true">↻</span></button></div></div>
}
