"""Local saved experiments with optional, cached translation of public text.

python3 -m benchmarks.memory.serve_dashboard start --open
"""
from __future__ import annotations

import argparse
import html
import json
import mimetypes
import re
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit,parse_qs
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / 'reports'
RUNTIME = REPORTS / 'dashboard_web_20261211'
DEFAULT_PORT = 8876
SERVICE = 'gomoku-memory-dashboard'
PAGES = {
    'memory': 'memory_sol61_8x_20261212/memory_browser.html',
    'plans': 'gomocup_plan_memory_30_20261211/PlanMemory三组结果.html',
    'gomocup': 'gomocup_memory_30_20261210/Gomocup30题结果.html',
    'traces': 'memory_trace_dashboard_20261210/Memory轨迹对照看板.html',
    'questions': 'question_audit_20261210/题目检查器.html',
}
ALLOWED_REPORTS = {Path(value).parts[0] for value in PAGES.values()}
ALLOWED_REPORTS.add('memory_sol61_8x_20261212')
ALLOWED_REPORTS.add('memory_four_way_20261212')
ALLOWED_REPORTS.update({'memory_calibrated_four_way_20261212','opponent_calibration_20261212'})


def explain_scores(page):
    """Expose the arithmetic without rewriting any saved experimental result."""
    folder = REPORTS / 'gomocup_memory_30_20261210'
    primary = {r['puzzle_id']: r for r in json.loads((folder / 'summary.json').read_text())['rows']}
    deeper = {r['puzzle_id']: r for r in json.loads((folder / 'summary_deep.json').read_text())['rows']}
    intro = '''<section class="intro" id="score-help"><h2>这里的“损失”怎么算？</h2>
<p><b>评价差 = 本轮已评估候选的最高引擎分 − 所选落点的引擎分。</b> 分数统一从本题当前执子方看，越高越好；不是训练loss，也不是输棋概率。</p>
<p>先走候选，再让外部引擎搜索对手应手；引擎给对手的分数取反，就是该候选的评价。0仅表示本次评估候选中并列最好，不保证必胜或全局最优。橙圈表示无Memory组，绿圈表示有Memory组，不代表好坏。</p>
<p>主评分与4倍节点预算各自重新评估、各有参照最佳值，不能将不同预算的分差直接当作同一把尺。加深后排序可能翻转。所有评价候选都败势时，仍可能有人相对分差为0。每题底部可展开原始分数与减法。</p></section>'''
    page = page.replace('<h1>Memory 独立30题结果</h1>', '<h1>Memory 独立30题结果</h1>' + intro, 1)
    def append(match):
        pid = match[2]
        a, b = primary[pid], deeper[pid]
        lines = []
        for name, record in [('预设评分', a), ('4倍节点复核', b)]:
            best = record['best_evaluated_value']
            values = record['candidate_values']
            pool = '；'.join(f'{move}：{value}' for move, value in sorted(values.items(), key=lambda x: (-x[1], x[0])))
            lines.append(f'<p><b>{name}</b>：本轮参照最佳分 {best}。已评估候选：{pool}。</p>')
            for arm, label in [('no_memory', '无Memory'), ('memory', '有Memory')]:
                answer = record['answers'][arm]
                lines.append(f'<p>{label} {answer["move"]}：对手评价 {-answer["value"]} → 本方评价 {answer["value"]}；'
                             f'<b>评价差 = ({best}) − ({answer["value"]}) = {answer["regret"]}</b>。</p>')
        if a['answers']['memory']['memory_kind'] == 'none':
            lines.append('<p><b>本题没有记忆注入。</b> 配置名“有Memory”表示开启了检索开关，不代表本题实际提供了经验。</p>')
        return match[1] + '<details class="score-arithmetic"><summary>“损失”的原始分数与逐步计算</summary>' + ''.join(lines) + '</details>' + match[3]
    return re.sub(r'(<article id="(gc26_\d+)".*?)(</article>)', append, page, flags=re.S)



def calibrated_card():
    folder=REPORTS/'memory_calibrated_four_way_20261212'
    title='有效搜索对手校准与四组复测'
    text='先检查搜索有效性并以训练来源无记忆对局校准，再冻结28盘四组实验。'
    if (folder/'protocol.json').exists():text='已冻结对手固定深度，28盘四组完整对局复测运行中。'
    if (folder/'final_results.json').exists():
        r=json.loads((folder/'final_results.json').read_text());labels={'none':'无记忆','local':'仅局部','whole':'仅整局','both':'两者结合'}
        text='28盘完成；'+'；'.join(labels[a]+' '+str(g['outcomes'].get('win',0))+'胜'+str(g['outcomes'].get('loss',0))+'负' for a,g in r['groups'].items())
    return '<section class="panel"><h2>'+title+'</h2><p>'+text+'</p><a class="button" href="/calibration">查看独立校准 ↗</a> <a class="button secondary" href="/calibrated-four">查看正式四组结果 ↗</a></section>'


def four_way_card():
    folder=REPORTS/'memory_four_way_20261212'
    if not (folder/'protocol.json').exists():return ''
    text='运行中：28盘完整对局，固定训练后59条局部计划＋15份整局复盘。'
    if (folder/'final_results.json').exists():
        result=json.loads((folder/'final_results.json').read_text())
        labels={'none':'无记忆','local':'仅局部','whole':'仅整局','both':'两者结合'}
        text='已完成28盘；'+'；'.join(labels[a]+' '+str(r['outcomes'].get('win',0))+'胜'+str(r['outcomes'].get('loss',0))+'负' for a,r in result['groups'].items())+'。'
    return '<section class="panel"><h2>新增：四组Memory完整对局对照</h2><p>'+text+'</p><a class="button" href="/four-way">查看四组结果与逐手回放 ↗</a></section>'


def online_summary_card():
    target = REPORTS / 'memory_sol61_8x_20261212/final_results.json'
    if not target.exists():
        return '<section class="panel"><h2>正在新增：15盘训练＋30盘完整对局</h2><p>6.1-sol总结经验、8倍本地搜索；测试期间Memory继续写入。</p><a class="button" href="/online">查看实时完整对局进度 ↗</a></section>'
    result = json.loads(target.read_text())
    a = result['groups']['no_memory']['outcomes']; b = result['groups']['memory']['outcomes']
    return (f'<section class="panel"><h2>已完成：15盘训练＋30盘完整对局</h2>'
            f'<p>无Memory：{a.get("win",0)}胜／{a.get("draw",0)}和／{a.get("loss",0)}负；'
            f'在线Memory：{b.get("win",0)}胜／{b.get("draw",0)}和／{b.get("loss",0)}负。</p>'
            f'<p>配对改善{result["paired_gains"]}组、回退{result["paired_regressions"]}组；实际记忆注入{result["actual_memory_injected_turns"]}手。'
            f'记忆从训练后v015持续更新至v{result["memory_final_version"]:03d}，共{result["memory_final_plans"]}条计划。</p>'
            '<p class="note">Skill关闭，6.1-sol赛后总结，8倍本地搜索。允许测试继续学习；15对配置来自6个原始开局及其对称变换。</p>'
            '<a class="button" href="/online">查看全部结果与逐手回放 ↗</a> '
            '<a class="button secondary" href="/memory">查看全部118条Memory ↗</a> '
            '<a class="button secondary" href="/reports/memory_sol61_8x_20261212/REPORT.md">阅读完整报告 ↗</a></section>')


def portal():
    folder = REPORTS / 'gomocup_memory_30_20261210'
    primary = json.loads((folder / 'summary.json').read_text())
    deep = json.loads((folder / 'summary_deep.json').read_text())
    questions = json.loads((folder / 'questions.json').read_text())['questions']
    old = json.loads((REPORTS / 'memory_trace_dashboard_20261210/trace_data.json').read_text())
    records = {row['puzzle_id']: row for row in primary['rows']}
    deeper = {row['puzzle_id']: row for row in deep['rows']}
    rows = []
    for name, data in [('预设外部引擎评分标准', primary), ('加深至 4 倍搜索预算复核', deep)]:
        a = data['arms']['no_memory']['near_optimal']
        b = data['arms']['memory']['near_optimal']
        rows.append(f'<tr><th scope="row">{name}</th><td>{a}/30</td><td>{b}/30</td></tr>')
    qrows = []
    for question in questions:
        pid = question['puzzle_id']; row = records[pid]; dr = deeper[pid]
        a, b = row['answers']['no_memory'], row['answers']['memory']
        kind = {'none': '无命中', 'conditional_lesson': '条件原则', 'geometric_case': '历史案例'}[b['memory_kind']]
        qrows.append(f'<tr><th scope="row"><a href="/gomocup#{pid}">{pid} ↗</a></th>'
                     f'<td>{html.escape(question["stratum_cn"])}</td><td>{a["move"]}</td><td>{b["move"]}</td>'
                     f'<td>{a["regret"]} / {b["regret"]}</td>'
                     f'<td>{dr["answers"]["no_memory"]["regret"]} / {dr["answers"]["memory"]["regret"]}</td><td>{kind}</td></tr>')
    historic = []
    for mode, stat in old['aggregate'].items():
        historic.append(f'<tr><th scope="row"><a href="/traces?comparison={mode}">{html.escape(old["comparisons"][mode])} ↗</a></th>'
                        f'<td>{stat["left_correct"]}/30</td><td>{stat["right_correct"]}/30</td></tr>')
    new_comparison = REPORTS / 'gomocup_plan_memory_30_20261211/comparison.json'
    plan_section = ''
    if new_comparison.exists():
        comparison = json.loads(new_comparison.read_text())
        planrows = []
        for variant, result in comparison['variants'].items():
            primary_counts=result['external_budgets']['primary']['counts'];deep_counts=result['external_budgets']['deep']['counts']
            planrows.append(f'<tr><th>{html.escape(result["label"])}</th><td>{primary_counts["no_memory"]}/30 → {primary_counts["memory"]}/30</td><td>{deep_counts["no_memory"]}/30 → {deep_counts["memory"]}/30</td></tr>')
        plan_section = '<section class="panel"><h2>新增：三项Memory改进 × 三种决策搜索</h2><div class="scroll"><table><thead><tr><th>决策设置</th><th>原外部评分：无→有Memory</th><th>加深外部评分：无→有Memory</th></tr></thead><tbody>'+''.join(planrows)+'</tbody></table></div><p class="note">同一30题，共享无记忆基础候选；保留基础候选、分支计划经验、我方续手验证均已接入。12步为目标，实际完成深度受预算约束。</p><a class="button" href="/plans">查看三组AB与逐题计划分支 ↗</a></section>'
    return '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Memory 实验看板</title><style>
*{box-sizing:border-box}body{margin:0;background:#f3f6fa;color:#21334b;font:14px/1.75 system-ui,-apple-system,"PingFang SC",sans-serif}main{max-width:1200px;margin:auto;padding:35px 26px}header{display:flex;align-items:center;justify-content:space-between;gap:20px}.eyebrow{font-size:11px;letter-spacing:2px;color:#167e70}h1{font-size:34px;margin:8px 0}h2{font-size:21px;margin:0 0 12px}.lead{color:#5f728b}.pill{background:#dff2e9;color:#18725f;padding:6px 12px;border-radius:20px;white-space:nowrap}.panel{background:white;border:1px solid #dce5ee;border-radius:14px;padding:25px;margin:24px 0}.actions{display:flex;flex-wrap:wrap;gap:12px;margin-top:20px}a{color:#176b96;text-decoration:none}a:hover{text-decoration:underline}.button{display:inline-block;border-radius:7px;padding:10px 16px;background:#127f72;color:white}.button.secondary{background:#eaf0f8;color:#315a87}.scroll{overflow:auto}table{width:100%;border-collapse:collapse;text-align:left;font-variant-numeric:tabular-nums}th,td{padding:13px 14px;border-bottom:1px solid #e7edf3}thead th{color:#65778e;font-size:12px;background:#f5f8fb}tbody th{font-weight:500}.results td{font-size:27px;font-weight:700}.results td:last-child{color:#127f72}.results thead th:nth-child(n+2){min-width:120px}.note{color:#63778f;font-size:12px;margin:15px 0 0}.finding{padding:14px 16px;border-left:3px solid #248876;background:#eef8f3;margin:18px 0}.question-table{font-size:12px}.question-table th,.question-table td{white-space:nowrap}.links{display:grid;grid-template-columns:1fr 1fr;gap:16px}.links a{display:block;background:#f3f7fb;border-radius:8px;padding:16px}.links small{display:block;color:#6c7d92}footer{font-size:12px;color:#74859a;margin:25px 0}@media(max-width:700px){main{padding:22px 15px}.panel{padding:18px}h1{font-size:27px}header{display:block}.pill{display:inline-block}.links{grid-template-columns:1fr}.results td{font-size:22px}.results th{min-width:165px}}
</style></head><body><main><header><div><p class="eyebrow">GOMOKU · MEMORY EXPERIMENTS</p><h1>Memory 实验看板</h1><p class="lead">查看评分对比，点击题号跳转到棋盘、两份回答和文字差异。</p></div><span class="pill">已完成 · 无 Skill · 30题配对</span></header>
'''+calibrated_card()+four_way_card()+online_summary_card()+plan_section+'''<section class="panel"><h2>Gomocup 独立 30 题对比（改进前）</h2><div class="scroll"><table class="results"><thead><tr><th scope="col">评判方式</th><th scope="col">无 Memory</th><th scope="col">有 Memory</th></tr></thead><tbody>'''+''.join(rows)+'''</tbody></table></div>
<p class="note">“合格”表示相对本次外部引擎评估候选的评价损失 ≤100；不是完整对局胜率。第二行为事后加深搜索复核，两组使用同一套30题。</p>
<div class="finding"><strong>目前没有可靠的 Memory 增益。</strong> 两组23题落点相同；加深复核中唯一新增合格题没有记忆命中。</div>
<div class="actions"><a class="button" href="/gomocup">打开全部30题棋盘与回答 ↗</a><a class="button secondary" href="/reports/gomocup_memory_30_20261210/REPORT.md">阅读完整报告 ↗</a><a class="button secondary" href="/traces">查看原30题消融看板 ↗</a></div></section>
<section class="panel"><h2>逐题快速跳转</h2><p class="note">点击题号进入该题。损失列均按“无 Memory / 有 Memory”排列，越小越接近本次评估的最佳候选。</p><div class="scroll"><table class="question-table"><thead><tr><th>题号</th><th>局面分层</th><th>无Memory落点</th><th>有Memory落点</th><th>预设评分损失</th><th>4倍预算损失</th><th>记忆类型</th></tr></thead><tbody>'''+''.join(qrows)+'''</tbody></table></div></section>
<section class="panel"><h2>原30题 · 多组消融结果</h2><p class="note">这组为原Skill战术题库，与上面的Gomocup30题分别统计。</p><div class="scroll"><table><thead><tr><th>比较配置</th><th>左侧配置</th><th>最终记忆</th></tr></thead><tbody>'''+''.join(historic)+'''</tbody></table></div></section>
<section class="links"><a href="/traces">原30题轨迹对照<small>四种配置、候选分析、提示差异和逐题总结</small></a><a href="/questions">原50题来源检查器<small>逐手棋盘、目标、答案和来源棋谱</small></a></section>
<footer>真实调用结果 · deepseek-v4.1-flash-mb · 本机网页服务。页面每次打开读取保存结果，不会触发模型调用。</footer></main></body></html>'''


NAV = '''<div style="padding:11px 22px;background:#172c48;color:white;font:13px/1.8 system-ui;display:flex;gap:22px;flex-wrap:wrap"><a style="color:white" href="/">← 实验首页</a><a style="color:#a2e5d5" href="/gomocup">Gomocup 30题</a><a style="color:#c7d8f4" href="/traces">原30题轨迹</a><a style="color:#c7d8f4" href="/questions">原50题检查器</a></div>'''
NAV = NAV.replace('<a style="color:#a2e5d5"', '<a style="color:#a2e5d5" href="/plans">分支Memory三组AB</a><a style="color:#a2e5d5"', 1)
NAV += '<div style="padding:8px 22px;font:13px system-ui"><a href="/memory">查看当前Memory全部118条记录 ↗</a></div>'
NAV += '<div style="padding:8px 22px;font:13px system-ui"><a href="/four-way">四组Memory完整对局 ↗</a></div>'


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != '/api/translate-pair':
            self.send_error(404); return
        origin = self.headers.get('Origin')
        if origin and origin != 'http://' + self.headers.get('Host', ''):
            self.send_error(403); return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 240000:
                self.send_error(413); return
            payload = json.loads(self.rfile.read(length))
            from benchmarks.memory.dashboard_translation import translate_pair
            result = translate_pair(payload['left'], payload['right'])
            self.send_bytes(json.dumps(result, ensure_ascii=False).encode(), 'application/json; charset=utf-8')
        except Exception as exc:
            # Neither provider errors nor request credentials are exposed.
            message = '翻译暂未完成，已保留原文，请重试。'
            if isinstance(exc, ValueError):
                message = '译文校验未通过（坐标或数值），已保留原文，请重试。'
            self.send_bytes(json.dumps({'error': message}, ensure_ascii=False).encode(), 'application/json; charset=utf-8', 502)

    def send_bytes(self, data, content_type, status=200):
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = unquote(urlsplit(self.path).path)
        if path == '/calibration':
            from benchmarks.memory.calibration_page import page
            self.send_bytes(page().encode(),'text/html; charset=utf-8');return
        if path == '/calibrated-four/game':
            from benchmarks.memory.calibrated_four_report import game_page
            try:page=game_page(parse_qs(urlsplit(self.path).query).get('game',[''])[0])
            except (ValueError,FileNotFoundError):self.send_error(404);return
            self.send_bytes(page.encode(),'text/html; charset=utf-8');return
        if path == '/calibrated-four':
            from benchmarks.memory.calibrated_four_report import page
            self.send_bytes(page().encode(),'text/html; charset=utf-8');return
        if path == '/four-way/game':
            from benchmarks.memory.four_way_report import game_page
            try:page=game_page(parse_qs(urlsplit(self.path).query).get('game',[''])[0])
            except (ValueError,FileNotFoundError):self.send_error(404);return
            self.send_bytes(page.encode(),'text/html; charset=utf-8');return
        if path == '/four-way':
            from benchmarks.memory.four_way_report import page
            self.send_bytes(page().encode(),'text/html; charset=utf-8');return
        if path == '/online/game':
            from benchmarks.memory.online_report import game_page
            try:page=game_page(parse_qs(urlsplit(self.path).query).get('game',[''])[0])
            except (ValueError,FileNotFoundError):self.send_error(404);return
            self.send_bytes(page.encode(),'text/html; charset=utf-8');return
        if path == '/online':
            from benchmarks.memory.online_report import page
            self.send_bytes(page().encode(),'text/html; charset=utf-8')
            return
        if path == '/assets/translation.js':
            script = Path(__file__).with_name('dashboard_assets') / 'translation.js'
            self.send_bytes(script.read_bytes(), 'text/javascript; charset=utf-8')
            return
        if path == '/health':
            self.send_bytes(json.dumps({'service': SERVICE, 'version': 1}).encode(), 'application/json')
            return
        if path == '/':
            self.send_bytes(portal().encode(), 'text/html; charset=utf-8')
            return
        short = path.strip('/')
        if short in PAGES:
            query = urlsplit(self.path).query
            self.send_response(302)
            self.send_header('Location', '/reports/' + quote(PAGES[short], safe='/') + ('?' + query if query else ''))
            self.end_headers()
            return
        if not path.startswith('/reports/'):
            self.send_error(404); return
        relative = Path(path[len('/reports/'):])
        target = (REPORTS / relative).resolve()
        if (not relative.parts or relative.parts[0] not in ALLOWED_REPORTS
                or not target.is_relative_to(REPORTS.resolve()) or not target.is_file()
                or target.suffix not in {'.html', '.json', '.md', '.png'}):
            self.send_error(404); return
        data = target.read_bytes()
        content_type = mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
        if target.suffix == '.html':
            text = data.decode()
            if relative.as_posix() == PAGES['gomocup']:
                text = explain_scores(text)
            # Some older standalone pages omit an explicit body tag.
            text = text.replace('<body>', '<body>' + NAV, 1) if '<body>' in text else text.replace('<h1>', NAV + '<h1>', 1)
            if relative.parts[0] in {'gomocup_memory_30_20261210', 'memory_trace_dashboard_20261210','gomocup_plan_memory_30_20261211'}:
                text += '<script src="/assets/translation.js"></script>'
            self.send_bytes(text.encode(), 'text/html; charset=utf-8')
        elif target.suffix == '.md':
            page = '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>'+html.escape(target.stem)+'</title>'+NAV+'<pre style="max-width:1100px;margin:25px auto;padding:20px;white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.9 system-ui">'+html.escape(data.decode())+'</pre>'
            self.send_bytes(page.encode(), 'text/html; charset=utf-8')
        else:
            self.send_bytes(data, content_type + ('; charset=utf-8' if target.suffix == '.json' else ''))


def healthy(port):
    try:
        with urlopen(f'http://127.0.0.1:{port}/health', timeout=1) as response:
            return json.load(response).get('service') == SERVICE
    except (OSError, ValueError):
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('start', 'serve'), default='start', nargs='?')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT)
    parser.add_argument('--open', action='store_true')
    args = parser.parse_args()
    RUNTIME.mkdir(exist_ok=True)
    if args.action == 'serve':
        with ThreadingHTTPServer(('127.0.0.1', args.port), Handler) as server:
            server.serve_forever()
        return
    url = f'http://127.0.0.1:{args.port}/'
    if not healthy(args.port):
        with (RUNTIME / 'server.log').open('ab') as log:
            proc = subprocess.Popen([sys.executable, '-m', 'benchmarks.memory.serve_dashboard', 'serve', '--port', str(args.port)],
                                    cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                    start_new_session=True)
        for _ in range(40):
            if healthy(args.port):
                break
            if proc.poll() is not None:
                raise RuntimeError('Dashboard server failed to start; see server.log')
            time.sleep(.1)
        else:
            raise RuntimeError('Dashboard startup timed out')
        (RUNTIME / 'server.json').write_text(json.dumps({'pid': proc.pid, 'url': url, 'bind': '127.0.0.1'}, indent=2)+'\n')
    (RUNTIME / 'index.html').write_text(portal())
    if args.open:
        subprocess.run(['open', url], check=True)
    print(url, flush=True)


if __name__ == '__main__':
    main()
