from backend.app.contracts.provenance import Provenance
from backend.app.evaluation.dataset import load_dataset,task_for,draft_for


def test_namespaced_live_model_preserved():
    case=load_dataset()[0].cases[0]
    data=draft_for(case,task_for(case)).provenance.model_dump(mode="json")
    data["model_id"]="openai/gpt-oss-120b"
    assert Provenance.model_validate(data).model_id=="openai/gpt-oss-120b"
