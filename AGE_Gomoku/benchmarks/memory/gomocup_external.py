"""Gomocup source parsing and an isolated, auditable external Rapfi referee."""
from __future__ import annotations

import hashlib
import json
import queue
import re
import subprocess
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'reports/gomocup_memory_30_20261210'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_new(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write('\n')


def evaluation_value(text):
    match = re.fullmatch(r'([+-]?)M(\d+)', text)
    if match:
        return (-1 if match[1] == '-' else 1) * (30000-int(match[2]))
    return int(text)


def parse_psq(raw):
    """PSQ coordinates are 1-based; the first column is x, second y."""
    lines = raw.decode('utf-8', errors='replace').splitlines()
    if not lines or not lines[0].startswith('Piskvorky 15x15,'):
        raise ValueError('Not a 15x15 game')
    moves, metadata = [], []
    for line in lines[1:]:
        m = re.fullmatch(r'(\d+),(\d+),(\d+)', line.strip())
        if m and not metadata:
            x, y, _ = map(int, m.groups())
            if not 1 <= x <= 15 or not 1 <= y <= 15:
                raise ValueError('Out of board')
            move = chr(64 + x) + str(y)
            if move in moves:
                raise ValueError('Duplicate stone')
            moves.append(move)
        elif line.strip():
            metadata.append(line.strip())
    if len(metadata) < 2:
        raise ValueError('No player metadata')
    return moves, metadata


def canon(moves):
    points = [(ord(m[0])-65, int(m[1:])-1, i % 2) for i, m in enumerate(moves)]
    variants = []
    for swap in (False, True):
        for rx in (False, True):
            for ry in (False, True):
                a = []
                for x, y, c in points:
                    if swap:
                        x, y = y, x
                    a.append((14-x if rx else x, 14-y if ry else y, c))
                variants.append(tuple(sorted(a)))
    return min(variants)


class Rapfi:
    """Text protocol; one thread and a new process/empty hash for each request."""
    def __init__(self, binary=None, config=None):
        self.binary = Path(binary or OUT / 'judge/pbrain-rapfi')
        self.config = Path(config or OUT / 'judge/config.toml')

    def analyze(self, moves, nodes=200000, multipv=3, timeout=35, require_evaluation=True,
                max_depth=None, start_depth=None):
        args = [str(self.binary)]
        if self.config.exists():
            args += ['--config', str(self.config)]
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, bufsize=1,
                                cwd=self.binary.parent)
        messages = queue.Queue()
        def reader():
            for line in proc.stdout:
                messages.put(line.rstrip('\n'))
            messages.put(None)
        threading.Thread(target=reader, daemon=True).start()
        side = len(moves) % 2
        commands = ['START 15', 'INFO RULE 0', 'INFO THREAD_NUM 1',
                    'INFO MAX_MEMORY 268435456', 'INFO MAX_NODE ' + str(nodes),
                    'INFO TIMEOUT_TURN 30000', 'INFO TIMEOUT_MATCH 2147483647',
                    'INFO SHOW_DETAIL 2', 'YXBOARD']
        if max_depth is not None:
            if not isinstance(max_depth,int) or max_depth<1:raise ValueError('Invalid max depth')
            commands.insert(-1,'INFO MAX_DEPTH '+str(max_depth))
        if start_depth is not None:
            if not isinstance(start_depth,int) or start_depth<1:raise ValueError('Invalid start depth')
            commands.insert(-1,'INFO START_DEPTH '+str(start_depth))
        commands += [f'{ord(m[0])-65},{int(m[1:])-1},{1 if i%2==side else 2}'
                     for i, m in enumerate(moves)]
        commands += ['DONE', 'YXNBEST ' + str(multipv)]
        request = '\n'.join(commands) + '\n'
        started = time.perf_counter()
        proc.stdin.write(request); proc.stdin.flush()
        output, records, history, active, final = [], {}, [], {}, None
        deadline = time.monotonic() + timeout
        try:
            while time.monotonic() < deadline:
                line = messages.get(timeout=max(.01, deadline-time.monotonic()))
                if line is None:
                    raise RuntimeError('Referee exited before returning a move')
                output.append(line)
                if line.startswith('ERROR'):
                    raise RuntimeError('Referee protocol/configuration error: ' + line[:160])
                if line.startswith('INFO PV ') and not line.endswith('DONE'):
                    active = {'pv_index': int(line.split()[-1])}
                elif line == 'INFO PV DONE':
                    if 'bestline' in active:
                        records[active['pv_index']] = dict(active)
                        history.append(dict(active))
                elif line.startswith('INFO ') and active:
                    _, name, *value = line.split()
                    if name == 'EVAL':
                        active['eval'] = evaluation_value(value[0])
                        active['eval_text'] = value[0]
                    elif name in ('DEPTH', 'SELDEPTH', 'TOTALNODES', 'TOTALTIME'):
                        active[name.lower()] = int(value[0])
                    elif name == 'WINRATE':
                        active['winrate'] = float(value[0])
                    elif name == 'BESTLINE':
                        active['bestline'] = [chr(65+int(p.split(',')[0]))+str(int(p.split(',')[1])+1)
                                              for p in value if re.fullmatch(r'\d+,\d+', p)]
                elif re.fullmatch(r'\d+,\d+', line):
                    x, y = map(int, line.split(',')); final = chr(65+x)+str(y+1)
                    break
            if final is None:
                raise TimeoutError('Referee timeout')
            if not records and require_evaluation:
                raise RuntimeError('Referee did not expose evaluation')
            common_depths = set.intersection(*(set(r['depth'] for r in history if r['pv_index'] == k)
                                              for k in range(multipv)))
            if common_depths:
                depth = max(common_depths)
                records = {r['pv_index']: r for r in history if r['depth'] == depth}
            result = {'best_move': final, 'lines': [records[k] for k in sorted(records)],
                      'complete_multipv_depth': max(common_depths) if common_depths else None,
                      'node_budget': nodes, 'multipv': multipv,
                      'elapsed_ms': int((time.perf_counter()-started)*1000),
                      'evaluation_available':bool(records),
                      'request': request, 'output': output}
            assert final not in moves
            return result
        finally:
            try:
                proc.stdin.write('END\n'); proc.stdin.flush()
                proc.wait(timeout=3)
            except (BrokenPipeError, OSError, subprocess.TimeoutExpired):
                proc.kill(); proc.wait()
            proc.stdout.close(); proc.stdin.close()


def source_games(rejected=None):
    archive = OUT / 'sources/gomocup2026results.zip'
    with zipfile.ZipFile(archive) as z:
        for name in sorted(z.namelist()):
            if not name.startswith('Freestyle15_') or not name.endswith('.psq'):
                continue
            raw = z.read(name)
            try:
                moves, metadata = parse_psq(raw)
            except ValueError as exc:
                if rejected is not None:
                    rejected.append({'archive_member': name, 'reason': str(exc)})
                continue
            yield moves, {'archive_member': name, 'record_sha256': hashlib.sha256(raw).hexdigest(),
                          'players': metadata[:2], 'trailing_metadata': metadata[2:],
                          'opening_id': int(Path(name).stem.split('_')[0])}
