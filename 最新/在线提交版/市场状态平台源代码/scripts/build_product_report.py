"""Build submission/brief, four bonus sections and recording guide from the same release evidence.
Run from the repository root: python scripts/build_product_report.py [--html-only]
"""
from __future__ import annotations
import argparse
import base64
from html import escape
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import sys

HERE=Path(__file__).resolve().parent
DOCS=HERE.parent/"docs"
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))
from scripts.release_validation import check_numbers, local_metrics, record_outputs
D=json.loads((DOCS/"verification.json").read_text(encoding="utf-8"))
Q=D["quadrant"]
MM=D["multimodal_ablation"]
B=D["backtests"]
P=D["performance"]
T=D["windows_tests"]
E=D["examples"]
A=D["auc_paired"]
X=json.loads((DOCS/"evidence"/"external-volatility.json").read_text(encoding="utf-8"))
BT=P["burst"]
JM=P["jmeter"]
WS=P["realtime"]
SHELL=P["shell"]["visible_ms"]
ROWS=D["data"]["tables"]
CSS=(HERE/"report.css").read_text(encoding="utf-8")
VER=D["version"]
day=D["date"]
LOCAL_RUN=local_metrics(DOCS)


def grid(*cols, cls=""):
    return f'<div class="grid {cls}">'+"".join("<div>"+s+"</div>" for s in cols)+"</div>"


def panel(title,body,css="box"):
    return f'<div class="{css}"><h2>{title}</h2><p>{body}</p></div>'


def tile(value,label,desc=""):
    return f'<div class="tile"><b>{value}</b><span>{label}</span><div class="mini">{desc}</div></div>'


def slab(title,body):
    return f'<div class="slab"><h3>{title}</h3><p>{body}</p></div>'


def note(text,warning=False):
    return '<div class="note'+(' warn' if warning else '')+'">'+text+'</div>'


def tbl(cols,rows,css="",mark=(),warn=()):
    s='<table class="'+css+'"><thead><tr>'+''.join(f"<th>{c}</th>" for c in cols)+'</tr></thead><tbody>'
    for i,row in enumerate(rows):
        name="mark" if i in mark else ("caution" if i in warn else "")
        s+='<tr class="'+name+'">'+''.join(f"<td>{v}</td>" for v in row)+'</tr>'
    return s+'</tbody></table>'


def shot(file,cap="",css="shot"):
    img=base64.b64encode((DOCS/"screenshots"/(file+".png")).read_bytes()).decode()
    return f'<figure><img class="{css}" alt="{escape(cap)}" src="data:image/png;base64,{img}"/>'+(
        f"<figcaption>{cap}</figcaption>" if cap else "")+"</figure>"


def flow(group,*steps):
    cards='<i>→</i>'.join(f'<span><b>{title}</b><small>{desc}</small></span>' for title,desc in steps)
    return f'<div class="flow"><div class="group">{group}</div><div class="path">{cards}</div></div>'


def page(section,title,summary,body,source,hero=False):
    return dict(section=section,title=title,summary=summary,body=body,source=source,hero=hero)


def graph(keys,values,labels,*,height=260,low=None,high=None,limit=None):
    """One horizontal plotting area with a shared, explicitly labelled y axis."""
    ink=["#007962","#375fa1","#ae591d"]
    w=970
    x=lambda i:64+i*(w-100)/max(1,len(keys)-1)
    lo=min(min(a) for a in values) if low is None else low
    hi=max(max(a) for a in values) if high is None else high
    y=lambda v:height-32-(v-lo)*(height-82)/(hi-lo)
    items=[f'<svg xmlns="http://www.w3.org/2000/svg" class="chart" viewBox="0 0 {w} {height}" role="img">']
    for j,title in enumerate(labels):
        a=65+j*262
        items.append(f'<rect x="{a}" y="14" width="23" height="4" fill="{ink[j]}"/><text x="{a+31}" y="21" fill="#385463">{title}</text>')
    for step in range(5):
        v=lo+(hi-lo)*step/4
        items.append(f'<path d="M64 {y(v):.2f}H{w-33}" stroke="#d9e3e6"/><text x="51" y="{y(v)+4}" fill="#426176" text-anchor="end">{v:.2f}</text>')
    if limit is not None:
        items.append(f'<path d="M64 {y(limit)}H{w-33}" stroke="#ad501e" stroke-width="2" stroke-dasharray="7 6"/>')
    for i in sorted(set(round(t*(len(keys)-1)/4) for t in range(5))):
        items.append(f'<text x="{x(i)}" y="{height-6}" text-anchor="middle" fill="#426176">{keys[i]}</text>')
    for j,series in reversed(list(enumerate(values))):
        pts=" ".join(f"{x(i):.1f},{y(v):.2f}" for i,v in enumerate(series))
        items.append(f'<polyline points="{pts}" stroke="{ink[j]}" stroke-width="2.8" fill="none" stroke-linejoin="round"/>')
        if len(series)<12:
            for i,v in enumerate(series):
                items.append(f'<circle cx="{x(i)}" cy="{y(v)}" r="4" fill="{ink[j]}"/>')
    return "".join(items)+"</svg>"


def fmt(v):
    return f"{v:.2f}%"


def doc(pages,title):
    parts=['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>'+title+'</title><style>'+CSS+'</style></head><body>']
    for i,p in enumerate(pages,1):
        tag='page hero' if p['hero'] else 'page'
        parts.append(f'''<article class="{tag}"><header><b>市场状态平台　/　{p['section']}</b><span>{title}　　{day}</span></header>
        <main><h1>{p['title']}</h1><p class="lede">{p['summary']}</p>{p['body']}</main>
        <footer><span>{p['source']}</span><b>{i:02d}　/　{len(pages):02d}</b></footer></article>''')
    return "\n".join(parts)+"</body></html>"


def print_pdf(files):
    from playwright.sync_api import sync_playwright
    paths=[os.environ.get("CHROME_BIN"),shutil.which("google-chrome"),shutil.which("chromium"),
           r"C:\Program Files\Google\Chrome\Application\chrome.exe",r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]
    browser=next((p for p in paths if p and Path(p).exists()),None)
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=browser,headless=True)
        p=b.new_page()
        p.emulate_media(media="print")
        for file in files:
            p.goto(file.as_uri(),wait_until="load")
            p.evaluate("document.fonts.ready")
            check=p.evaluate("""() => [...document.querySelectorAll('article')].map((a,i)=>{
                const bottom=a.querySelector('footer').getBoundingClientRect().top;
                const end=a.querySelector('main').getBoundingClientRect().bottom;
                const overflow=Array.from(a.querySelectorAll('table,td,th,.panel,.box,main,pre')).filter(e=>e.scrollWidth>e.clientWidth+3);
                return {page:i+1,gap:Math.round(bottom-end),bad:overflow.map(e=>e.textContent.slice(0,18)),images:[...a.querySelectorAll('img')].every(e=>e.complete && e.naturalWidth>0)}
            })""")
            print(file.stem,"clearance (px)",[r["gap"] for r in check])
            errors=[r for r in check if r["gap"]<8 or r["bad"] or not r["images"]]
            if errors:
                raise ValueError(f"Layout error in {file}: {errors}")
            p.pdf(path=str(file.with_suffix(".pdf")),prefer_css_page_size=True,print_background=True,tagged=True)
        b.close()


def main():
    from report_product import product
    from report_bonus import bonus
    from report_video import guide, companion
    parser=argparse.ArgumentParser()
    parser.add_argument("--html-only",action="store_true")
    parser.add_argument("--only",nargs="+")
    args=parser.parse_args()
    failures = check_numbers(D, X)
    if failures:
        raise ValueError("报告数字不一致 " + "、".join(failures))
    primary=product()
    quality=D["data"]["quality"]
    gmm=Q["alert_validation_oos"]["GMM避险"]
    digest=[primary[k] for k in (0,1,2,6,8,len(primary)-1)]
    digest[0]=dict(digest[0], summary=(
        f'{quality["physical_files"]} 份文件对应 {quality["audit_items"]} 项审计，'
        f'{quality["on_time_categories"]}/{quality["category_count"]} 类时效达标。'
        f'GMM 避险在样本外触发 {gmm["triggers"]} 日，命中 {gmm["hits"]} 日，'
        f'同期基准发生率为 {gmm["base_rate"]:.2%}。'))
    outputs={
        "PRODUCT_FULL_REPORT":("产品与技术方案",primary),
        "COMPETITION_SUBMISSION_REPORT":("赛前评审摘要",digest),
        "BONUS_REPORTS":("加分材料与实测记录",bonus()),
        "VIDEO_GUIDE":("录制流程与逐段口播",guide()),
    }
    files=[]
    for key,(title,group) in outputs.items():
        if args.only and key not in args.only:
            continue
        if not 0<len(group)<=40:
            raise ValueError("Page count")
        path=DOCS/(key+".html")
        path.write_text(doc(group,title),encoding="utf-8")
        files.append(path)
    if not args.only or 'VIDEO_GUIDE' in args.only:
        companion()
    if not args.html_only:
        print_pdf(files)
        if not args.only:
            record_outputs(DOCS)


if __name__=="__main__":
    sys.modules["build_product_report"]=sys.modules[__name__]
    main()
