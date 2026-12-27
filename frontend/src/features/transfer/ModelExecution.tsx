const object=(value:unknown):Record<string,unknown>=>value&&typeof value==='object'&&!Array.isArray(value)?value as Record<string,unknown>:{};
export function ModelExecution({run}:{run:unknown}){
 const data=object(run),metadata=object(data.model_metadata);
 if(typeof metadata.model_id!=='string')return null;
 const calls=(Array.isArray(data.trace_events)?data.trace_events:[]).map(object).filter(event=>event.event_type==='MODEL_RESPONSE_RECEIVED').map(event=>object(event.payload));
 const changed=new Set(calls.map(call=>`${call.provider}/${call.model_id}`)).size>1;
 return <div className="model-execution"><p>Reported effective model · {String(metadata.provider)} / {metadata.model_id} · {String(metadata.provider_mode)}</p>{calls.length>0&&<details><summary>Model responses in this run ({calls.length})</summary>{changed&&<p>Different models responded during this execution. Each received response is listed below.</p>}<ol>{calls.map((call,i)=><li key={String(call.request_id??i)}>{String(call.provider??'Unknown provider')} / {String(call.model_id??'Unknown model')} · {String(call.provider_mode??'Unknown mode')}</li>)}</ol></details>}</div>
}
