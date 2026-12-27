import {useEffect,useState} from 'react';
import {request} from '../../api/client';
import {type Probe} from './types';
export {type Probe} from './types';
const value=(n:number|null|undefined,unit:string)=>typeof n==='number'?`${n.toFixed(3)} ${unit}`:'Unavailable';
export function ProbeEvidence({id,recorded}:{id:string;recorded?:Probe|null}){
 const [probe,setProbe]=useState<Probe|null>(null),[error,setError]=useState('');
 useEffect(()=>{if(recorded!==undefined){setProbe(recorded);return}let active=true;request<Probe>(`/transfer/probes/${encodeURIComponent(id)}`).then(x=>{if(active)setProbe(x)}).catch(e=>{if(active)setError(e.message)});return()=>{active=false}},[id,recorded]);
 return <details><summary>Inspect counterfactual experiment</summary>{error?<p role="alert">{error}</p>:probe?<><dl className="transfer-scope">{[['Baseline',value(probe.baseline_median_ms,'ms')],['Candidate',value(probe.candidate_median_ms,'ms')],['Observed speedup',value(probe.speedup,'×')],['Write overhead',value(probe.write_overhead_ratio,'×')],['Probe budget',value(probe.write_overhead_budget,'×')],['Correctness',probe.correct?'Passed':'Failed'],['Performance conclusive',probe.performance_conclusive?'Yes':'No']].map(([key,val])=><div key={key}><dt>{key}</dt><dd>{val}</dd></div>)}</dl><p>{probe.rationale}</p><p>This budget governs the counterfactual probe. Feedback from an applied task is recorded separately.</p></>:<p role="status">{recorded===null?'Probe measurements are not included in this artifact.':'Loading probe measurements…'}</p>}</details>
}
