"""Explicit live model integration matrix against a running local backend."""
import argparse
import json
from pathlib import Path
import stat
import time
import uuid

import httpx


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--url",default="http://127.0.0.1:8011")
    parser.add_argument("--pace",type=float,default=35)
    parser.add_argument("--output",type=Path,default=Path("data/live-matrix"))
    parser.add_argument("--provider-route", choices=["auto", "local", "groq"], default="auto")
    parser.add_argument("--token-file", type=Path, help="Private file containing the API bearer token (never logged)")
    parser.add_argument("--agent-token-file", type=Path, help="Optional private file containing the Mode 2 agent bearer token (defaults to --token-file)")
    parser.add_argument("--resume",action="store_true",help="Reuse completed, failure-free cases from this output directory")
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    def load_headers(path: Path | None) -> dict[str, str]:
        if path is None:
            return {}
        if path.is_symlink() or not path.is_file() or stat.S_IMODE(path.stat().st_mode) not in (0o400, 0o600):
            parser.error("token file must be regular, private and not a symlink")
        token=path.read_text().strip()
        if not token:
            parser.error("token file is empty")
        return {"Authorization":"Bearer "+token}
    headers=load_headers(args.token_file)
    agent_headers=load_headers(args.agent_token_file) if args.agent_token_file is not None else headers
    client=httpx.Client(base_url=args.url,headers=headers,timeout=360,trust_env=False)
    agent_client=client if agent_headers == headers else httpx.Client(base_url=args.url,headers=agent_headers,timeout=360,trust_env=False)
    fixtures={f["fixture_id"]:f for f in client.get("/api/v1/verification/fixtures").raise_for_status().json()}
    books=client.get("/api/v1/verification/runbooks").raise_for_status().json()
    configs=[
        ("create_index","orders","index",{"table_id":"orders","column_ids":["customer_id"],"expected_effects":["Improve selective customer lookup"]}),
        ("analyze_table","analyze","statistics",{"table_id":"orders"}),
        ("retry_with_backoff","lock","locking",{"max_attempts":5,"initial_delay_ms":20,"maximum_delay_ms":100,"deadline_ms":1000}),
        ("cache_read_query","cache","cache",{"query_template_id":"query_template_orders_lookup","ttl_seconds":30}),
    ]
    results=[]
    for action,name,suffix,fields in configs:
        f=fixtures[f"fixture_sqlite_{name}_v1"]
        task={"task_id":"live_"+uuid.uuid4().hex,"description":f"Evaluate {action} for the registered {f['fault']} fixture. Use only its registered orders/customer_id targets.",
              "fault_type":f["fault"],"database_engine":"SQLITE","database_version":f["sqlite_version"],"workload_profile":f["workload"],
              "fixture_id":f["fixture_id"],"query_template_id":f["query_template_id"],"table_ids":f["table_ids"],"row_count_band":f["row_count_band"]}
        typed={"action_id":action,"fixture_id":f["fixture_id"],"database_engine":"SQLITE",**fields}
        scope={"database_engine":"SQLITE","fault_type":f["fault"],"workload_profile":f["workload"],"query_pattern":f["query_template_id"],"table_size_band":f["row_count_band"]}
        draft={"title":f"{action} under registered conditions","description":"The specified action improves the measured objective and preserves correct results.",
               "fault_type":f["fault"],"scope":scope,"action":typed,"expected_effects":["Improve measured objective"],
               "claims":[{"claim_id":"correctness","statement":"The action preserves correct results in the registered fixture.","claim_type":"CORRECTNESS","criticality":"CRITICAL","expected_observation":"result correctness","required_evidence_types":["SANDBOX_RUN"]}],
               "provenance":{"source_agent_id":"agent_alpha","source_run_id":"live_input","source_task_id":task["task_id"],"source_type":"STRUCTURED_LESSON","source_reference":"User supplied live integration case","prompt_version":"live-matrix-v1","provider":"manual","model_id":"manual","execution_trace_reference":"live_input"}}
        for mode,route,payload in [
            ("mode1","verify-lesson",{"task_context":task,"lesson_text":"Extract a narrowly scoped candidate from this experience. The action preserved the query results in the registered fixture. Details follow: "+json.dumps(draft),"source_agent_id":"agent_alpha"}),
            ("mode2","solve-and-verify",{"task":task,"agent_id":"agent_alpha","execution_policy":{"max_tool_steps":1}}),
            ("mode3","runbook-verify",{"task":task,"lesson_draft":draft,"runbook":next(b for b in books if b["runbook_id"].endswith(suffix))}),
        ]:
            saved = args.output/f"{action}_{mode}.json"
            if args.resume and saved.is_file():
                prior = json.loads(saved.read_text())
                if prior.get("failure") is None and prior.get("verification_report") is not None:
                    item={"action":action,"mode":mode,"http":200,"status":prior.get("status"),
                          "lifecycle":prior.get("lifecycle_status"),"failure":None,"reused":True}
                    results.append(item)
                    (args.output/"summary.json").write_text(json.dumps(results,indent=2))
                    print(json.dumps(item),flush=True)
                    continue
            start=time.monotonic()
            active_client = agent_client if mode == "mode2" else client
            response=active_client.post("/api/v1/modes/"+route,json={**payload,"provider_route":args.provider_route})
            data=response.json()
            (args.output/f"{action}_{mode}.json").write_text(json.dumps(data,indent=2))
            item={"action":action,"mode":mode,"http":response.status_code,"status":data.get("status"),"lifecycle":data.get("lifecycle_status"),"failure":data.get("failure"),"seconds":round(time.monotonic()-start,2)}
            results.append(item)
            (args.output/"summary.json").write_text(json.dumps(results,indent=2))
            print(json.dumps(item),flush=True)
            time.sleep(args.pace)
    print("Completed live matrix",flush=True)


if __name__=="__main__":
    main()
