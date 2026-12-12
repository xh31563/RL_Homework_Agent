"""Recover post-decision bookkeeping assertions using saved replies, no API calls.

Original records remain immutable. Corrected records live in a separate folder
and retain measured wire counts, timings, usage and responses from the real run.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

from benchmarks.memory.no_skill30 import OUTPUT

REPLAY = r'''
import sys,json
from pathlib import Path
base,arm,pid=sys.argv[1:];base=Path(base)
protocol=json.loads((base/'protocol.json').read_text());config=protocol['arms'][arm]
snapshot=base/'snapshots'/config['snapshot_arm'];sys.path.insert(0,str(snapshot))
from src.core.engine import GomokuHarnessEngine
from src.core.llm_client import LLMClient,extract_json_object
from src.memory.store import EpisodicMemoryStore
from benchmarks.puzzles.puzzle_runner import replay_board,board_candidates
raw=json.loads((base/'results'/arm/(pid+'.json')).read_text())
q=next(q for q in json.loads((base/'questions.json').read_text())['puzzles'] if q['puzzle_id']==pid)
calls=iter(raw['calls']);count=[0]
def handler(system,user,schema,reflect):
 c=next(calls);count[0]+=1
 assert c['system']==system and c['user']==user and c['schema']==schema
 return extract_json_object(c['response_content'])
store=EpisodicMemoryStore(str(base/'memories'/(config['memory_arm']+'.json'))) if config['memory_arm'] else None
engine=GomokuHarnessEngine(LLMClient(mock_mode=True,mock_handler=handler),skill_router=None,memory_store=store,enable_skills=False,enable_memory=store is not None,candidate_radius=2,sim_depth=2,enable_forcing_proof=True)
board=replay_board(q['moves']);options=board_candidates(board)
move,trace=engine.choose_move(board,options,objective=q.get('objective') or '')
assert count[0]==len(raw['calls'])
assert not trace.active_skills and not trace.skill_candidate_checks and not trace.skill_checked_candidates
t=trace.to_dict()
# Mock replay's estimated tokens/timings are NOT measurement replacements.
t['api_calls']=len(raw['calls']);t['prompt_tokens']=raw['client_usage']['prompt_tokens'];t['completion_tokens']=raw['client_usage']['completion_tokens'];t['token_usage_estimated']=False;t['latency_ms']=raw['elapsed_ms']
raw.update({'error':None,'error_kind':None,'final_move':move,'exact_hit':move in q['best_moves'],'model_raw_hit':trace.model_selected_move in q['best_moves'],'legal':move in options,'trace':t,'memory_diagnostics':getattr(store,'last_diagnostics',{}),
 'recovery':{'reason':'post-decision assertion confused generic fill-to-three candidates with Skill insertion','method':'offline saved-response replay; every request system/user/schema asserted identical; zero additional API calls','original_record_preserved':str(Path('results')/arm/(pid+'.json')),'measurement':'real original usage/time/calls retained; replay token estimates discarded'}})
print(json.dumps(raw,ensure_ascii=False))
'''


def main():
    recovered = []
    for p in sorted((OUTPUT / "results").rglob("*.json")):
        row = json.loads(p.read_text())
        if row.get("error") != "AssertionError":
            continue
        destination = OUTPUT / "recovered_results" / row["arm"] / p.name
        if destination.exists():
            continue
        result = subprocess.run([sys.executable, "-c", REPLAY, str(OUTPUT), row["arm"], row["puzzle_id"]],
                                capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        if result.returncode:
            raise RuntimeError("Saved response replay did not match for " + row["arm"] + " " + row["puzzle_id"])
        restored = json.loads(result.stdout)
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("x", encoding="utf-8") as stream:
            json.dump(restored, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        recovered.append({"arm": row["arm"], "puzzle_id": row["puzzle_id"], "final_move": restored["final_move"],
                          "exact_hit": restored["exact_hit"], "additional_api_calls": 0})
    print(json.dumps({"recovered": recovered}, ensure_ascii=False))


if __name__ == "__main__":
    main()
