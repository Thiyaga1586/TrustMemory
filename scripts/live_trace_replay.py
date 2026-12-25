"""Replay actual observed live runs through unstructured extraction."""
import json
from pathlib import Path
import time
import httpx

c=httpx.Client(base_url="http://127.0.0.1:8011",timeout=180,trust_env=False)
for action in ("create_index","analyze_table","cache_read_query"):
    path=Path("data/live-matrix") / f"{action}_mode2.json"
    run=json.loads(path.read_text())
    task=run["experience"]["environment_scope"]
    task={k:v for k,v in task.items() if k!="constraints"}
    task.update(task_id=run["task_id"]+"_replay",description="Extract a candidate from the measured execution trace.",fault_type=run["extracted_lesson"]["fault_type"])
    source={"observations":run["experience"]["observations"],"actions":run["agent_run"]["action_requests"],"tool_results":[{"status":r["status"],"observations":r["observations"],"metrics":r["metrics"]} for r in run["agent_run"]["tool_results"]]}
    r=c.post("/api/v1/modes/verify-lesson",json={"task_context":task,"lesson_text":"Observed execution record. Extract only supported, narrowly scoped claims. "+json.dumps(source),"source_agent_id":"agent_alpha"})
    data=r.json()
    Path(f"data/live-matrix/{action}_trace_replay.json").write_text(json.dumps(data,indent=2))
    print(action,r.status_code,data.get("status"),data.get("lifecycle_status"),data.get("failure"),flush=True)
    time.sleep(45)
