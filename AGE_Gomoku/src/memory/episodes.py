"""Whole-game reflections retrieved by attack/defense state and recent history.

This is a separate, opt-in context layer. It never proposes a board coordinate
or calls a simulator. Local plan retrieval and validation remain unchanged.
"""
import json
import re
from pathlib import Path

from src.common.schemas import MemoryHint
from src.memory.plans import PlanMemoryStore

TACTICAL_FIELDS = (
    'my_win_moves', 'opp_win_moves', 'my_open_fours', 'opp_open_fours',
    'my_rush_fours', 'opp_rush_fours', 'my_open_threes', 'opp_open_threes',
    'my_fork_points', 'opp_fork_points',
)


def state_features(threats, move_count):
    if hasattr(threats, 'to_dict'):
        threats = threats.to_dict()
    return {'phase': threats.get('phase', 'midgame'), 'move_count': move_count,
            'tactics': [k for k in TACTICAL_FIELDS if threats.get(k)]}


def overlap(a, b):
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if a or b else 0.0


def episode_score(query, previous, stage):
    # Empty/common phase alone cannot retrieve a strategic episode.
    if not set(query['tactics']) & set(stage['state']['tactics']):
        return 0.0
    return (.6 * overlap(query['tactics'], stage['state']['tactics'])
            + .2 * (query['phase'] == stage['state']['phase'])
            + .1 * max(0, 1 - abs(query['move_count'] - stage['state']['move_count']) / 30)
            + .1 * overlap(previous, stage['previous_tactics']))


def clean_prose(value):
    # Source absolute coordinates have no meaning on a new board.
    return re.sub(r'(?<![A-Za-z0-9])[A-O](?:1[0-5]|[1-9])(?![A-Za-z0-9])',
                  '（来源坐标略）', str(value))


class WholeGameMemoryStore:
    def __init__(self, path, threshold=.60):
        self.episodes = json.loads(Path(path).read_text())['episodes']
        self.threshold = threshold
        self.last_diagnostics = {}

    def retrieve_verified(self, ctx):
        query = state_features(ctx.threats, len(ctx.moves))
        previous = []
        if len(ctx.moves) >= 4:
            from src.common.board_utils import FastBoard
            from src.core.tools import scan_threats
            b = FastBoard()
            for move in ctx.moves[:-2]:
                b.play_stone(move)
            previous = state_features(scan_threats(b), len(b.moves))['tactics']
        ranked = []
        for episode in self.episodes:
            scored = [(episode_score(query, previous, s), s) for s in episode['stages']]
            if not scored:
                continue
            score, stage = max(scored, key=lambda r: r[0])
            if score >= self.threshold:
                ranked.append((score, episode['episode_id'], episode, stage))
        ranked.sort(key=lambda r: (-r[0], r[1]))
        self.last_diagnostics = {'query': query, 'previous_tactics': previous,
                                 'threshold': self.threshold, 'episodes_available': len(self.episodes),
                                 'matched_episode_ids': [], 'suggested_moves': []}
        if not ranked:
            return MemoryHint()
        score, eid, episode, stage = ranked[0]
        payload = {'episode_id': eid, 'retrieval_similarity': round(score, 4),
                   'source_outcome': episode['outcome'], 'whole_game_review': episode['summary'],
                   'ordered_milestones': episode['milestones'],
                   'similar_source_stage': stage,
                   'scope': 'historical_observation_and_hypotheses_not_a_causal_win_label'}
        text = ('Whole-game strategic memory. Compare the present position with the attack/defense '
                'trajectory, plan changes and failure conditions below. This provides no move coordinates '
                'and cannot establish a forced win or override current tactical evidence. A lost source '
                'game does not make every preceding decision bad.\n'
                + json.dumps(payload, ensure_ascii=False))
        self.last_diagnostics.update({'matched_episode_ids': [eid], 'selected': payload})
        return MemoryHint(matched_case_ids=[eid], prompt_text=text)

    def validate_with_simulation(self, hint, sim_table):
        # Strategic analogy is not a candidate; do not pretend tactical validation.
        return hint


class LocalSummaryStore(PlanMemoryStore):
    """Same lesson metadata used in the previous 45-game experiment."""
    def retrieve_verified(self, ctx):
        hint = super().retrieve_verified(ctx)
        by_id = {p['plan_id']: p for p in self.plans}
        for plan in hint.plans:
            source = by_id[plan['plan_id']]
            plan.update({k: source.get(k) for k in ['lesson', 'evidence_role', 'summarizer_model']})
        return hint


class CombinedMemoryStore:
    def __init__(self, local=None, whole=None):
        self.local, self.whole = local, whole
        self.last_diagnostics = {}
        self._whole_hint = MemoryHint()

    @staticmethod
    def merge(local, whole):
        return MemoryHint(
            matched_case_ids=list(local.matched_case_ids) + list(whole.matched_case_ids),
            mapped_warnings=list(local.mapped_warnings),
            prompt_text='\n\n'.join(t for t in [local.prompt_text, whole.prompt_text] if t),
            suggested_moves=list(local.suggested_moves), plans=list(local.plans))

    def _diagnostics(self):
        self.last_diagnostics = {'local': self.local.last_diagnostics if self.local is not None else {},
                                 'whole': self.whole.last_diagnostics if self.whole is not None else {}}

    def retrieve_verified(self, ctx):
        local = self.local.retrieve_verified(ctx) if self.local is not None else MemoryHint()
        self._local_hint = local
        self._whole_hint = self.whole.retrieve_verified(ctx) if self.whole is not None else MemoryHint()
        self._diagnostics()
        return self.merge(local, self._whole_hint)

    def validate_with_simulation(self, hint, sim_table):
        local = (self.local.validate_with_simulation(self._local_hint, sim_table)
                 if self.local is not None else MemoryHint())
        self._diagnostics()
        return self.merge(local, self._whole_hint)
