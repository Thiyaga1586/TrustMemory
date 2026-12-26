export interface TransferTrace {trace_id:string;lesson_id:string;lesson_version:number;receiving_agent_id:string;receiving_task_id:string;initial_decision:string;final_decision:string;rationale:string;matched_preconditions:string[];mismatched_preconditions:string[];unknown_preconditions:string[];evidence_references:string[];probe_id:string|null;probe_outcome:string|null;decided_at:string}
export function isTransferTrace(value:unknown):value is TransferTrace {
 if(!value||typeof value!=='object')return false;
 const row=value as Record<string,unknown>;
 return ['trace_id','lesson_id','receiving_agent_id','receiving_task_id','rationale','decided_at'].every(key=>typeof row[key]==='string')
 && Number.isInteger(row.lesson_version)&&Number(row.lesson_version)>0
 && ['DIRECT_TRANSFER','PROBE_REQUIRED','ABSTAIN'].includes(String(row.initial_decision))
 && ['DIRECT_TRANSFER','PROBE_REQUIRED','ABSTAIN'].includes(String(row.final_decision))
 && ['matched_preconditions','mismatched_preconditions','unknown_preconditions','evidence_references'].every(key=>Array.isArray(row[key])&&(row[key] as unknown[]).every(item=>typeof item==='string'));
}

export interface Probe {baseline_median_ms:number|null;candidate_median_ms:number|null;speedup:number|null;write_overhead_ratio:number|null;write_overhead_budget?:number|null;correct:boolean;performance_conclusive:boolean;decision_after_probe:string;rationale:string}
export function isProbe(value:unknown):value is Probe {
 if(!value||typeof value!=='object')return false;
 const row=value as Record<string,unknown>;
 return typeof row.rationale==='string'&&typeof row.correct==='boolean'&&typeof row.performance_conclusive==='boolean'
 && ['DIRECT_TRANSFER','PROBE_REQUIRED','ABSTAIN'].includes(String(row.decision_after_probe))
 && ['baseline_median_ms','candidate_median_ms','speedup','write_overhead_ratio'].every(key=>row[key]===null||typeof row[key]==='number'&&Number.isFinite(row[key]))
 && (row.write_overhead_budget===undefined||row.write_overhead_budget===null||typeof row.write_overhead_budget==='number'&&Number.isFinite(row.write_overhead_budget));
}
