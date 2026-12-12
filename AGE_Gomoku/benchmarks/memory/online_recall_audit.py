"""Read-only retrieval audit; never changes a game, memory, or threshold."""
import json
from collections import Counter

from benchmarks.memory.online_sol import OUT, dump, now
from src.common.board_utils import FastBoard, label, xy
from src.core.perception import build_board_context
from src.memory.plans import map_offset
from src.memory.store import _collect_focus_points, _infer_query_threat_tags, _tag_jaccard
from src.memory.symmetry_d4 import apply_transform_patch, extract_patch, flatten_patch, patch_similarity


def audit():
    games = []
    for path in sorted((OUT / 'games').glob('test_*/game.json')):
        game = json.loads(path.read_text())
        if game['arm'] != 'memory':
            continue
        state = json.loads((OUT / 'memory_versions' / f"v{game['memory_version']:03d}.json").read_text())
        board = FastBoard()
        for move in game['scenario']['opening_moves']:
            board.play_stone(xy(move))
        decisions = []
        fast_paths = 0
        for row in game['turns']:
            if row['actor'] == 'agent' and row['trace'].get('fast_path'):
                fast_paths += 1
            elif row['actor'] == 'agent':
                legal = sorted(label((x, y)) for x in range(15) for y in range(15)
                               if board.is_legal((x, y)))
                ctx = build_board_context(board, allowed_options=legal)
                tags = _infer_query_threat_tags(ctx.threats)
                best = None
                passed = []
                for focus in _collect_focus_points(ctx, max_points=5):
                    patch = extract_patch(ctx.board_matrix, focus, ctx.side, 9)
                    flats = [flatten_patch(apply_transform_patch(patch, t)) for t in range(8)]
                    for plan in state['plans']:
                        scores = [patch_similarity(flat, plan['canonical_key']) for flat in flats]
                        transform = max(range(8), key=lambda t: scores[t])
                        geometry = scores[transform]
                        score = (.85 * geometry + .15 * _tag_jaccard(tags, plan['tags'])
                                 if tags and plan['tags'] else geometry)
                        move = map_offset(plan['first_local'], focus, transform)
                        candidate = {'plan_id': plan['plan_id'], 'score': score,
                                     'geometry': geometry, 'move': move,
                                     'legal': move in legal,
                                     'source_outcome': plan['source_outcome']}
                        if best is None or score > best['score']:
                            best = candidate
                        if geometry >= .5 and score >= .65:
                            passed.append(candidate)
                diagnostics = row.get('memory_diagnostics', {})
                decisions.append({'ply': row['ply'], 'best_match': best,
                                  'threshold_pass_count': len(passed),
                                  'legal_positive_pass_count': sum(p['legal'] and p['source_outcome'] != 'eventual_source_loss' for p in passed),
                                  'retrieved_before_validation': len(diagnostics.get('retrieved_plans', [])),
                                  'rejected_actions': diagnostics.get('rejected_plan_actions', []),
                                  'actual_injected_ids': row['trace']['memory_hits']})
            board.play_stone(xy(row['move']))
        games.append({'game_id': game['game_id'], 'outcome': game['outcome'],
                      'memory_version': game['memory_version'], 'plans_available': len(state['plans']),
                      'fast_path_turns_without_query': fast_paths,
                      'query_turns': len(decisions),
                      'injected_turns': sum(bool(d['actual_injected_ids']) for d in decisions),
                      'decisions': decisions})
    all_decisions = [d for g in games for d in g['decisions']]
    best_scores = [d['best_match']['score'] for d in all_decisions if d['best_match']]
    result = {'created': now(), 'completed_memory_games': len(games),
              'thresholds_unchanged': {'geometry_floor': .5, 'score_floor': .65},
              'query_turns': len(all_decisions),
              'threshold_pass_turns': sum(d['threshold_pass_count'] > 0 for d in all_decisions),
              'legal_positive_pass_turns': sum(d['legal_positive_pass_count'] > 0 for d in all_decisions),
              'injected_turns': sum(bool(d['actual_injected_ids']) for d in all_decisions),
              'highest_match_score': max(best_scores) if best_scores else None,
              'memory_start_versions': dict(Counter(g['memory_version'] for g in games)),
              'games': games}
    target = OUT / 'recall_audits' / (now().replace(':', '-') + '.json')
    result['report_path'] = str(target.relative_to(OUT))
    dump(target, result)
    print(json.dumps({k: v for k, v in result.items() if k != 'games'}, ensure_ascii=False))
    print('saved', target.relative_to(OUT))
    return result


if __name__ == '__main__':
    audit()
