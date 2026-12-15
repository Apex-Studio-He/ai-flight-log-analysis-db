"""Self-contained local report built from the latest case revisions."""
from html import escape as esc
from types import SimpleNamespace

import history

LABELS = {"open": "未解决", "partial": "部分改善", "pending": "待验证", "resolved": "已解决"}
KINDS = dict(feedback="飞手反馈", header="日志头", chart="分析图", prior_analysis="历史分析",
             hypothesis="推测", counterevidence="对照证据", proposal="曾提建议",
             reported_change="自述已改", unknown="缺少证据")
HEAD = """<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'">
<title>穿越机 · 飞行案例库</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f7;color:#183141;font:15px/1.65 system-ui,'Microsoft YaHei',sans-serif}
main{max-width:1080px;margin:auto;padding:36px 24px 80px}h1{font-size:32px;margin:2px 0 8px;letter-spacing:1px}
em{font:600 12px monospace;letter-spacing:2px;color:#13746d}p{margin:0;color:#52697b}section,nav{display:flex;gap:12px;margin:23px 0}
section div{flex:1;padding:15px 18px;background:#143447;color:#cadddf;border-radius:9px}strong{display:block;font-size:28px;color:white}
nav{flex-wrap:wrap;align-items:center}input,select{font:inherit;color:inherit;border:1px solid #c3cfd5;border-radius:6px;padding:9px;background:white}
input{flex:1;min-width:150px}details{background:white;margin:10px 0;border:1px solid #dae2e6;border-radius:9px;overflow:hidden}
summary{cursor:pointer;padding:16px 18px;display:grid;grid-template-columns:85px 1fr auto;align-items:center;gap:10px}
summary:hover,details[open] summary{background:#ecf6f5}b{font-size:17px}small{font-weight:400;color:#647a87;display:block;overflow-wrap:anywhere;margin-top:3px;font-size:13px}
i{font:600 12px monospace;color:#136b63}span{font-size:13px;padding:3px 9px;border-radius:5px;background:#edf1f6}
.open{background:#ffede4;color:#9b440f}.partial,.resolved{background:#def5eb;color:#156047}
article{padding:0 20px 12px}article div{display:grid;grid-template-columns:84px 1fr;gap:10px;border-top:1px solid #eef0f3;padding:13px 0}
article div span{align-self:start;text-align:center}article p{color:#233e51;overflow-wrap:anywhere}
footer{margin-top:22px;color:#657a86;font-size:13px}
@media(max-width:660px){main{padding:20px 12px}section{display:grid;grid-template-columns:1fr 1fr}
section div{padding:10px}summary{grid-template-columns:1fr auto}summary b{grid-row:2;grid-column:1/-1}
input{flex-basis:100%}article{padding:0 12px}article div{grid-template-columns:1fr}article div span{justify-self:start}}
</style><main><em>FLIGHT LOGS / LOCAL</em><h1>穿越机 · 飞行案例库</h1>
<p>展开案例可核对来源和未解问题。历史分析沿用当时的记录，本页没有重新计算频谱。日志头只反映选取的参数。</p>"""
END = r"""<footer>本地快照 · 文件按内容去重，一份文件可以有多个飞行段。同一份日志可支持不同案例。请勿公开包含私人记录的页面。</footer>
</main><script>
const rows=[...document.querySelectorAll('details')],controls=[...document.querySelectorAll('input,select')];
function filter(){
 const [q,fw,status]=controls.map(x=>x.value.trim().toLowerCase());
 let n=0;
 for(const r of rows){
   r.hidden=!!((fw && fw!==r.dataset.fw)||(status && status!==r.dataset.state)||
      !q.split(/\s+/).every(s=>r.textContent.toLowerCase().includes(s)));
   if(!r.hidden)n++;
 }
 document.querySelector('output').textContent=n?'显示 '+n+' 个案例':'没有匹配案例，请调整筛选。';
}
for(const el of controls)el.addEventListener('input',filter);
filter();
</script></html>"""


def report(conn, output):
    if output.suffix.lower() != ".html":
        raise ValueError("请将报告保存为 .html 文件")
    stats = history.stats(conn)
    opts = SimpleNamespace(firmware=None, status=None, aircraft=None, id=None, tag=None,
                           term="", limit=200, offset=0, all_revisions=False)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as f:
        f.write(HEAD + "<section>")
        for label, count in (("当前案例", stats["current_history"]), ("去重日志文件", stats["recordings"]),
                             ("事件记录", sum(stats["events_by_kind"].values())),
                             ("未解决", stats["history_by_status"].get("open", 0))):
            f.write(f"<div>{label}<strong>{count}</strong></div>")
        f.write('</section><nav><input type="search" aria-label="搜索" placeholder="搜索机型、症状、参数或文件名">'
                '<select aria-label="固件"><option value="">全部固件</option>')
        for fw, in conn.execute("SELECT DISTINCT firmware FROM current_history ORDER BY firmware"):
            f.write(f'<option value="{esc(fw)}">{esc(fw.upper())}</option>')
        f.write('</select><select aria-label="状态"><option value="">全部状态</option>')
        for status, label in LABELS.items():
            f.write(f'<option value="{status}">{label}</option>')
        f.write('</select><output aria-live="polite"></output></nav>')
        while batch := history.search(conn, opts):
            for r in batch:
                state, fw = r["status"], esc(r["firmware"])
                f.write(f'<details data-fw="{fw}" data-state="{state}"><summary><i>{fw.upper()} ＋</i>'
                        f'<b>{esc(r["title"])}<small>{esc(r["description"])}</small></b>'
                        f'<span class="{state}">{LABELS[state]}</span></summary><article>'
                        f'<small>{esc(r["id"])} · 修订 {r["revision"]} · {esc(" / ".join(r["tags"]))}</small>')
                for e in r["events"]:
                    origin = [e["origin"]]
                    if "log" in e:
                        origin += [" / ".join(e["files"]), f'第 {e["segment"]} 段', e["version"] or ""]
                    f.write(f'<div><span>{KINDS[e["kind"]]}</span><p>{esc(e["note"])}'
                            f'<small>{esc(" · ".join(origin))}</small></p></div>')
                f.write("</article></details>")
            opts.offset += len(batch)
        f.write(END)
    return {"file": str(output), "count": stats["current_history"]}
