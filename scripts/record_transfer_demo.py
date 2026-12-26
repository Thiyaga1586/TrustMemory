"""Record actual isolated SQLite runs with the explicitly deterministic provider."""
import argparse
import json
import sqlite3
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from backend.app.core.config import Settings
from backend.app.memory.api.services import MemoryServices
from backend.app.memory.db import MemoryDatabase, MemoryDatabaseSettings
from backend.app.adapters.memory.live_memory_client import LiveMemoryAdapter
from backend.app.verification.service import RealVerifier
from backend.app.orchestration.dependency_container import build_container
from backend.app.evaluation.dataset import load_dataset, task_for
from backend.app.contracts.modes import Mode2Request
from backend.app.verification.fixtures import get_fixture


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    with TemporaryDirectory(prefix='transfer-recording-') as directory:
        root=Path(directory)
        settings=Settings.from_env({'APP_ENV':'test','DEPENDENCY_MODE':'live','LLM_PROVIDER':'fake'})
        memory=MemoryServices.from_database(MemoryDatabase(MemoryDatabaseSettings(path=root/'memory.sqlite3')),
            policy_version=settings.verification_policy_version,strict_eligibility=True)
        verifier=RealVerifier(policy_version=settings.verification_policy_version,evidence_path=root/'evidence.sqlite3')
        container=build_container(settings,memory=LiveMemoryAdapter(memory),verifier=verifier)
        dataset,_=load_dataset()
        case=next(case for case in dataset.cases if case.case_id=='case_01')
        with sqlite3.connect(root/'memory.sqlite3') as conn:
            initial={'alpha_episodes':conn.execute('SELECT COUNT(*) FROM episodes WHERE agent_id=?',('agent_alpha',)).fetchone()[0],
                     'beta_episodes':conn.execute('SELECT COUNT(*) FROM episodes WHERE agent_id=?',('agent_beta',)).fetchone()[0],
                     'lessons':conn.execute('SELECT COUNT(*) FROM lessons').fetchone()[0]}
        task=task_for(case,'recorded_alpha')
        alpha=container.mode_service.solve_and_verify(Mode2Request(task=task,agent_id='agent_alpha'))
        if not alpha.candidate or alpha.failure or not alpha.lifecycle_status or alpha.lifecycle_status.value != "VERIFIED":
            raise RuntimeError('The Alpha recording did not produce a verified candidate')
        with sqlite3.connect(root/'memory.sqlite3') as conn:
            beta_pre=conn.execute('SELECT COUNT(*) FROM episodes WHERE agent_id=?',('agent_beta',)).fetchone()[0]
        beta=container.mode_service.solve_and_verify(Mode2Request(
            task=task.model_copy(update={'task_id':'recorded_beta','task_metadata':{'fake_scenario':'use_retrieved_lesson'}}),
            agent_id='agent_beta',execution_policy={'publish_candidate':False,'request_verification':False}))
        def challenge(fixture_id,task_id):
            fixture=get_fixture(fixture_id)
            return container.mode_service.solve_and_verify(Mode2Request(task=task.model_copy(update={
                'task_id':task_id,'fixture_id':fixture_id,'workload_profile':fixture.workload,
                'fault_type':fixture.fault,'row_count_band':fixture.row_count_band}),agent_id='agent_beta',
                execution_policy={'publish_candidate':False,'request_verification':False}))
        wrong=challenge('fixture_sqlite_write_v1','recorded_wrong_workload')
        hold=challenge('fixture_sqlite_orders_holdout_v1','recorded_holdout')
        result={'mode':'recorded_deterministic_sqlite','git_sha':subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),
            'source_worktree_dirty':bool(subprocess.check_output(['git','status','--porcelain'],text=True).strip()),'run_id':'isolated-recorded-example','initial_counts':initial,
            'beta_episodes_before_first_run':beta_pre,'alpha':alpha.model_dump(mode='json'),
            'beta_pos':beta.model_dump(mode='json'),'beta_wh':wrong.model_dump(mode='json'),'beta_hold':hold.model_dump(mode='json'),
            'decisions':[trace.model_dump(mode='json') for trace in container.lineage_store.list_decision_traces()],
            'probes':{trace.probe_id:container.lineage_store.get_probe(trace.probe_id).model_dump(mode='json',exclude={'evidence_payload'}) for trace in container.lineage_store.list_decision_traces() if trace.probe_id and container.lineage_store.get_probe(trace.probe_id)},
            'lineage':container.lineage_store.get_lineage(alpha.candidate.lesson_id)}
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(json.dumps(result,indent=2))
        print(json.dumps({'alpha':alpha.lifecycle_status,'beta_failure':str(beta.failure),
            'decisions':[trace.final_decision.value for trace in container.lineage_store.list_decision_traces()]}))


if __name__=='__main__':
    main()
