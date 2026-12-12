"""Budgeted tactical minimax extensions, with honest completion metadata."""
from __future__ import annotations

from src.common.board_utils import xy,label
from src.core.tools import scan_threats,_top_tactical_moves,evaluate_board_score


class BudgetExhausted(Exception):pass


def extend_candidates(board,candidates,node_budget=48,max_total_plies=7):
    """Additional search after shared 3-ply simulation; fixed cap per candidate.

    Completeness refers ONLY to the selected tactical beam, never all legal moves.
    Iterative search results replace the prior iteration only when completed.
    """
    result={};side=board.now_playing
    for move in candidates:
        b=board.clone();b.play_stone(xy(move));nodes=0;max_seen=1
        def search(remaining,alpha,beta,ply):
            nonlocal nodes,max_seen
            if nodes>=node_budget:raise BudgetExhausted()
            nodes+=1;max_seen=max(max_seen,ply)
            if b.is_ended():return (100000.0 if b.winner==side else -100000.0 if b.winner else 0.0),[]
            if remaining==0:return evaluate_board_score(b,side),[]
            threats=scan_threats(b)
            # Forced winning/blocking points are included before selective alternatives.
            limit=4 if ply==1 else 2
            choices=_top_tactical_moves(b,threats,limit=limit)
            maximizing=b.now_playing==side
            best=float('-inf') if maximizing else float('inf');line=[]
            for m in choices:
                if not b.is_legal(xy(m)):continue
                b.play_stone(xy(m))
                try:value,pv=search(remaining-1,alpha,beta,ply+1)
                finally:b.undo_move()
                if maximizing and value>best or not maximizing and value<best:best=value;line=[m]+pv
                if maximizing:alpha=max(alpha,best)
                else:beta=min(beta,best)
                if alpha>=beta:break
            if not line:return evaluate_board_score(b,side),[]
            return best,line
        completed=[];exhausted=False
        # 3-ply already available; use successive complete horizons from 4 upward.
        for target in range(4,max_total_plies+1):
            try:
                value,line=search(target-1,float('-inf'),float('inf'),1)
                completed.append({'total_plies':target,'value':round(value,2),'line':[move]+line})
            except BudgetExhausted:
                exhausted=True;break
            if abs(value)>=100000:break
        result[move]={'requested_total_plies':max_total_plies,'extra_node_cap':node_budget,'extra_nodes_used':nodes,
                      'completed_iterations':completed,'completed_total_plies':completed[-1]['total_plies'] if completed else 3,
                      'max_visited_ply':max_seen,'budget_exhausted':exhausted,
                      'value':completed[-1]['value'] if completed else None,
                      'line':completed[-1]['line'] if completed else [],
                      'scope':'selective_tactical_minimax_not_all_legal_replies_no_global_proof'}
    return result
