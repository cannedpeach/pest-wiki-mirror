#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PEST Wiki -> AI-friendly static mirror.

Pulls all public article pages from pest.miraheze.org through the MediaWiki API,
converts wikitext into clean Markdown, and writes a static site into ./docs for
GitHub Pages. The HTML side follows the original wiki's dark "Klein blue"
terminal aesthetic (hero panel, sectioned cards, portrait-led character files);
Markdown + llms.txt stay plain for AI crawlers.

No third-party dependencies: runs on Python 3 in GitHub Actions as-is.
"""

import os
import re
import io
import json
import html
import time
import urllib.parse
import urllib.request

API = "https://pest.miraheze.org/w/api.php"
WIKI = "https://pest.miraheze.org/wiki/"
SITE_TITLE = "PEST/虫害"
PAGES_SUBDIR = "pages"
ASSETS_SUBDIR = "assets"

EXCLUDE_TITLES = {
    "PEST聊天室数据", "PEST论坛数据", "图库评论", "留言",
    "TEST", "TEST3", "Test", "测试", "家族模板测试", "立绘测试", "示范页",
    "模板中心", "模板工具箱",
}
EXCLUDE_PREFIXES = ("新建",)

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0 "
              "pest-wiki-mirror/1.0 (AI-readable static mirror; contact: GitHub @cannedpeach)")

DOCS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs")


# ---------------------------------------------------------------- HTTP ----
def fetch(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def api(params, retries=3):
    params = dict(params)
    params["format"] = "json"
    params["formatversion"] = "2"
    url = API + "?" + urllib.parse.urlencode(params)
    last = None
    for i in range(retries):
        try:
            return json.loads(fetch(url).decode("utf-8"))
        except Exception as e:  # noqa
            last = e
            time.sleep(1.5 * (i + 1))
    raise last


def list_pages():
    out, cont = [], {}
    while True:
        p = {"action": "query", "list": "allpages", "apnamespace": "0", "aplimit": "max"}
        p.update(cont)
        j = api(p)
        out.extend((x["pageid"], x["title"]) for x in j["query"]["allpages"])
        if "continue" not in j:
            break
        cont = j["continue"]
    return out


def get_wikitexts(titles):
    result = {}
    for i in range(0, len(titles), 20):
        batch = titles[i:i + 20]
        j = api({"action": "query", "prop": "revisions",
                 "rvprop": "content", "rvslots": "main", "titles": "|".join(batch)})
        for pg in j["query"]["pages"]:
            rev = pg.get("revisions")
            if not rev or "slots" not in rev[0]:
                continue
            result[pg["title"]] = rev[0]["slots"]["main"].get("content", "")
    return result


def list_images():
    out, cont = [], {}
    while True:
        p = {"action": "query", "list": "allimages", "ailimit": "max", "aiprop": "url|size"}
        p.update(cont)
        j = api(p)
        out.extend(j["query"]["allimages"])
        if "continue" not in j:
            break
        cont = j["continue"]
    return out


def load_snapshot(path):
    with io.open(path, encoding="utf-8") as f:
        d = json.load(f)
    return [(x["id"], x["title"]) for x in d["all"]], d["wt"], d["imgs"]


# ---------------------------------------------------------- wikitext -> md -
def find_template_end(text, start):
    depth = 0
    i = start
    while i < len(text) - 1:
        if text[i:i + 2] == "{{":
            depth += 1; i += 2; continue
        if text[i:i + 2] == "}}":
            depth -= 1; i += 2
            if depth == 0:
                return i
            continue
        i += 1
    return -1


def parse_template(body):
    parts, cur, depth = [], [], 0
    i = 0
    while i < len(body):
        if body[i:i + 2] == "{{":
            depth += 1; cur.append(body[i:i + 2]); i += 2; continue
        if body[i:i + 2] == "}}":
            depth -= 1; cur.append(body[i:i + 2]); i += 2; continue
        if body[i] == "|" and depth == 0:
            parts.append("".join(cur)); cur = []; i += 1; continue
        cur.append(body[i]); i += 1
    parts.append("".join(cur))
    if not parts:
        return "", [], []
    name = parts[0].strip()
    named, unnamed = [], []
    for p in parts[1:]:
        if "=" in p:
            k, v = p.split("=", 1)
            named.append((k.strip(), v.strip()))
        else:
            s = p.strip()
            if s:
                unnamed.append(s)
    return name, named, unnamed


def clean_inline(s):
    s = re.sub(r"<!--.*?-->", "", s, flags=re.S)
    s = re.sub(r"\{\{(?:cite|r|lang|lang-zh|nowrap|small|大|小)\|([^}]*)\}\}", r"\1", s)
    s = re.sub(r"\{\{[^{}]*\}\}", "", s)
    s = re.sub(r"\[\[(?:File|文件|Image|图像):([^\]|]+)(?:\|[^\]]*)?\]\]", r"\1", s, flags=re.I)
    s = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", s)
    s = re.sub(r"\[\[([^\]]+)\]\]", r"\1", s)
    s = re.sub(r"\[(https?://\S+?)\s+([^\]]+)\]", r"[\2](\1)", s)
    s = re.sub(r"\[(https?://\S+?)\]", r"[\1](\1)", s)
    s = s.replace("'''", "**").replace("''", "*")
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def wikitext_to_markdown(title, wt):
    text = re.sub(r"<!--.*?-->", "", wt, flags=re.S)
    text = re.sub(r"__[A-Z]+__", "", text)
    blocks, buf = [], []
    i = 0

    def flush():
        if buf:
            blocks.append(("text", "".join(buf).strip("\n")))
            buf.clear()

    while i < len(text):
        if text[i:i + 2] == "{{":
            end = find_template_end(text, i)
            if end < 0:
                buf.append(text[i:]); i = len(text); break
            name, named, unnamed = parse_template(text[i + 2:end - 2])
            flush()
            fields = [(k, clean_inline(v)) for k, v in named if clean_inline(v)]
            if fields:
                blocks.append(("fields", (name, fields)))
            elif clean_inline(name):
                blocks.append(("note", clean_inline(name)))
            i = end
            continue
        buf.append(text[i]); i += 1
    flush()

    out = []
    for kind, payload in blocks:
        if kind == "fields":
            name, fields = payload
            out.append("## " + (name or "资料卡"))
            for k, v in fields:
                out.append("- **%s**：%s" % (k, v))
            out.append("")
            continue
        if kind == "note":
            if payload:
                out.append("*%s*" % payload); out.append("")
            continue
        lines = []
        for ln in payload.split("\n"):
            if re.match(r"^\s*\[\[(?:分类|Category):", ln):
                continue
            h = re.match(r"^(=+)\s*(.*?)\s*\1\s*$", ln)
            if h:
                lines.append("#" * min(len(h.group(1)) + 1, 6) + " " + clean_inline(h.group(2)))
                continue
            m = re.match(r"^(\s*)([*#]+)\s*(.*)$", ln)
            if m:
                indent = "  " * (len(m.group(1)) // 2)
                marker = "-" if "*" in m.group(2) else "1."
                lines.append(indent + marker + " " + clean_inline(m.group(3)))
                continue
            if re.match(r"^\s*-{4,}\s*$", ln):
                lines.append("---"); continue
            if re.match(r"^\s*\[\[(?:File|文件|Image|图像):", ln, re.I):
                lines.append("![" + clean_inline(ln) + "]"); continue
            cleaned = clean_inline(ln)
            if cleaned:
                lines.append(cleaned)
        t = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
        if t:
            out.append(t); out.append("")

    md = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    header = "# %s\n\n> 来源：[%s](%s)\n\n" % (
        title, title, WIKI + urllib.parse.quote(title.replace(" ", "_")))
    return header + md + "\n"


# -------------------------------------------------------- metadata helpers -
CAT_PRIORITY = ["角色", "虫族角色", "家族", "组织", "虫族", "学院",
                "历史", "地理", "博物", "二创", "索引"]

GROUPS = [
    {"no": "01", "name": "世界入口", "en": "WORLD", "cats": ["世界观", "地理", "历史", "博物"]},
    {"no": "02", "name": "角色档案", "en": "CHARACTERS", "cats": ["角色", "虫族角色"]},
    {"no": "03", "name": "家族与组织", "en": "FACTIONS", "cats": ["家族", "组织", "虫族"]},
    {"no": "04", "name": "学院与制度", "en": "INSTITUTION", "cats": ["学院"]},
    {"no": "05", "name": "二创与杂项", "en": "MISC", "cats": ["二创", "图片", "游戏", "漫画", "视频", "音乐", "立绘", "其他"]},
    {"no": "06", "name": "索引与导航", "en": "INDEX", "cats": ["索引"]},
]


def page_cat(wt):
    cats = re.findall(r"\[\[分类[:：]([^\]|]+)", wt)
    for p in CAT_PRIORITY:
        if p in cats:
            return p
    return cats[0].strip() if cats else "其他"


def page_portrait(title, wt, images):
    m = re.search(r"\|\s*立绘\s*=\s*([^\n|]+)", wt)
    if not m:
        return None
    name = m.group(1).strip()
    for im in images:
        if im["name"] == name:
            return ASSETS_SUBDIR + "/" + urllib.parse.quote(name)
    return None


def first_sentence(md):
    """Meaningful short description from the first body line."""
    for ln in md.split("\n"):
        s = ln.strip()
        if not s or s.startswith("#") or s.startswith(">") or s.startswith("!"):
            continue
        if s.startswith("- "):
            continue
        s = re.sub(r"[*\[\]]", "", s).strip()
        # cut at first sentence break
        s = re.split(r"[。！？]", s)[0]
        if len(s) > 12:
            return s[:90]
    return "PEST Wiki 档案条目"


# -------------------------------------------------------------- rendering -
def md_inline(s):
    s = html.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"\*(.+?)\*", r"<em>\1</em>", s)
    s = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", r'<img alt="\1" src="\2">', s)
    s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', s)
    return s


def md_to_html(md):
    """Render the non-field part of markdown as body HTML."""
    lines, out, para = md.split("\n"), [], []

    def flush():
        if para:
            out.append("<p>" + "<br>".join(md_inline(x) for x in para) + "</p>")
            para.clear()

    for ln in lines:
        if not ln.strip():
            flush(); continue
        h = re.match(r"^(#{1,6})\s+(.*)$", ln)
        if h:
            flush()
            lvl = min(len(h.group(1)) + 1, 6)
            out.append("<h%d>%s</h%d>" % (lvl, md_inline(h.group(2)), lvl))
            continue
        if ln.strip() == "---":
            flush(); out.append("<hr>"); continue
        b = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", ln)
        if b:
            flush()
            out.append("<li>" + md_inline(b.group(3)) + "</li>")
            continue
        q = re.match(r"^&gt;\s?(.*)$", ln)
        if q:
            flush(); out.append("<blockquote>" + md_inline(q.group(1)) + "</blockquote>"); continue
        if ln.startswith("> 来源"):
            continue
        para.append(ln)
    flush()
    return "\n".join(out)


# Shared CSS (from the local mockup, matching the original wiki's dark theme)
BASE_CSS = r"""
:root{
 --pest-bg-deep:#14161a;--pest-bg-body:#1b1e24;--pest-surface:#23272f;--pest-surface-hi:#2b3038;
 --pest-border:rgba(255,255,255,.08);--pest-border-hi:rgba(0,47,167,.55);
 --pest-klein:#002FA7;--pest-klein-soft:#1f4fd8;--pest-klein-glow:rgba(0,47,167,.35);
 --pest-accent:#4d7cff;--pest-text:#e8eaed;--pest-text-dim:#a7adb8;--pest-text-mute:#7d8491;
 --pest-radius:14px;--pest-radius-sm:10px;--pest-shadow:0 8px 24px rgba(0,0,0,.45);
 --pest-gap:18px;--pest-maxw:1280px;
}
*{box-sizing:border-box}
html{color-scheme:dark}
body{margin:0;background:var(--pest-bg-body);color:var(--pest-text);
 font:14px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
a{color:var(--pest-accent);text-decoration:none}
.top{height:46px;background:var(--pest-klein);display:flex;align-items:center;gap:10px;
 padding:0 22px;box-shadow:0 2px 12px rgba(0,0,0,.4)}
.top .search{height:30px;flex:1;max-width:1050px;background:#0a1c52;
 border:1px solid rgba(255,255,255,.18);border-radius:6px;color:#c9d6ff;
 padding:0 12px;display:flex;align-items:center;gap:8px;font-size:13px}
.top .ico{width:26px;height:26px;border:1px solid rgba(255,255,255,.3);border-radius:6px;
 display:grid;place-items:center;color:#fff;font-size:13px}
.brand{max-width:var(--pest-maxw);margin:0 auto;padding:22px 26px 10px;
 display:flex;align-items:center;gap:14px}
.logo{width:46px;height:46px;border-radius:12px;
 background:linear-gradient(145deg,#263a86,#0e1a4a);display:grid;place-items:center;
 border:1px solid var(--pest-border-hi);font-size:20px}
.brand h1{margin:0;font-size:24px;letter-spacing:.5px;font-weight:800}
.brand .nav{margin-top:4px;display:flex;gap:16px;font-size:12px;color:var(--pest-text-dim)}
.brand .nav b{color:var(--pest-text)}
.brand .right{margin-left:auto;text-align:right}
.brand .right .n{font-size:22px;font-weight:800;line-height:1}
.brand .right .l{font-size:11px;color:var(--pest-text-mute)}
.wrap{max-width:var(--pest-maxw);margin:0 auto;padding:0 26px 60px}
.sec{margin-top:44px}
.sec-h{display:flex;align-items:center;gap:10px;margin-bottom:16px}
.sec-h .no{font:12px ui-monospace,monospace;color:var(--pest-accent)}
.sec-h h3{margin:0;font-size:16px;font-weight:700}
.sec-h .en{margin-left:auto;font:11px ui-monospace,monospace;letter-spacing:2px;color:var(--pest-text-mute)}
.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:var(--pest-gap)}
.card{background:var(--pest-surface);border:1px solid var(--pest-border);
 border-radius:var(--pest-radius);overflow:hidden;box-shadow:var(--pest-shadow);
 transition:.18s;display:block;color:inherit;text-decoration:none}
.card:hover{transform:translateY(-3px);border-color:var(--pest-border-hi);
 box-shadow:0 12px 30px rgba(0,47,167,.28)}
.card .thumb{height:132px;background:#101216;position:relative;overflow:hidden;
 background-image:linear-gradient(rgba(255,255,255,.03) 1px,transparent 1px),
 linear-gradient(90deg,rgba(255,255,255,.03) 1px,transparent 1px);background-size:22px 22px}
.card .thumb img{width:100%;height:100%;object-fit:contain;object-position:center top}
.card .thumb .ph{position:absolute;inset:0;display:grid;place-items:center;
 color:#39404d;font:700 34px ui-monospace,monospace}
.card .bd{padding:14px 16px 16px}
.card .no{font:11px ui-monospace,monospace;color:var(--pest-text-mute);
 display:flex;justify-content:space-between}
.card .no em{font-style:normal;letter-spacing:1px}
.card h4{margin:8px 0 6px;font-size:15px}
.card p{margin:0;color:var(--pest-text-dim);font-size:12px;line-height:1.5;min-height:36px}
.card .tags{margin-top:12px;font-size:11px;color:var(--pest-text-mute)}
.note{margin-top:40px;padding:14px 18px;background:var(--pest-surface);
 border:1px solid var(--pest-border);border-left:3px solid var(--pest-accent);
 border-radius:8px;color:var(--pest-text-dim);font-size:12px}
.note code{background:#101216;padding:2px 5px;border-radius:4px}
@media(max-width:900px){.cards{grid-template-columns:repeat(2,1fr)}}
@media(max-width:600px){.cards{grid-template-columns:1fr}}
"""


def topbar(search=True):
    if search:
        return ('<div class="top"><div class="search" id="search">⌕ 搜索 PEST 档案内容…</div>'
                '<div class="ico">◔</div><div class="ico">✉</div><div class="ico">◉</div></div>')
    return ('<div class="top"><div class="search">⌕ PEST ARCHIVE MIRROR</div>'
            '<div class="ico">◔</div><div class="ico">✉</div><div class="ico">◉</div></div>')


def build_index(entries, ts):
    # entries: list of dict(title,file,src,desc,cat,thumb)
    groups_js = json.dumps(GROUPS, ensure_ascii=False)
    data_js = json.dumps(entries, ensure_ascii=False)
    hero = r"""
 <div class="hero">
  <div class="hero-main">
   <div class="hero-tag">// ARCADIA ARCHIVE MIRROR <i>· STATIC</i></div>
   <h2>PEST <span>/ 虫害</span></h2>
   <p>伊甸·阿卡迪亚学院档案镜像 —— AI 可读静态版。</p>
   <div class="chips"><a class="chip on" href="#s01">进入档案</a><a class="chip" href="#s02">角色名录</a><a class="chip" href="#s04">学院说明</a><a class="chip" href="#s01">世界观</a></div>
  </div>
  <div class="status">
   <h4>镜像状态 / STATUS <span class="dot"></span></h4>
   <div class="row"><span>完整性</span><b class="g">100%</b></div>
   <div class="row"><span>收录条目</span><b>__N__</b></div>
   <div class="row"><span>图片资源</span><b>__IMG__</b></div>
   <div class="row"><span>最近同步</span><b>__DATE__</b></div>
   <div class="row"><span>来源</span><b>pest.miraheze.org</b></div>
   <div style="margin-top:14px;color:var(--pest-text-mute)">› 静态快照，供检索</div>
  </div>
 </div>
 <div id="sections"></div>
 <div class="note">本镜像为原 wiki 的静态快照，供搜索引擎与联网 AI 检索。每个条目同时提供网页版与 Markdown 版（<code>llms.txt</code> 为 AI 索引）。内容更新请双击「一键同步.bat」。</div>
"""
    hero_extra = r"""
.hero{display:grid;grid-template-columns:1fr 270px;background:var(--pest-surface);
 border:1px solid var(--pest-border);border-radius:var(--pest-radius);
 box-shadow:var(--pest-shadow);overflow:hidden}
.hero-main{position:relative;padding:34px 30px;
 background-image:linear-gradient(rgba(255,255,255,.028) 1px,transparent 1px),
 linear-gradient(90deg,rgba(255,255,255,.028) 1px,transparent 1px);background-size:28px 28px}
.hero-main:before{content:"";position:absolute;inset:0;
 background:radial-gradient(700px 220px at 0% 40%,var(--pest-klein-glow),transparent 70%);pointer-events:none}
.hero-tag{position:relative;font:11px ui-monospace,monospace;letter-spacing:2px;color:var(--pest-text-mute)}
.hero-tag i{color:#ffb454;font-style:normal}
.hero h2{position:relative;margin:18px 0 8px;font-size:46px;line-height:1.05;font-weight:850;letter-spacing:1px}
.hero h2 span{color:var(--pest-text-dim)}
.hero p{position:relative;color:var(--pest-text-dim);margin:0 0 24px}
.chips{position:relative;display:flex;gap:8px;flex-wrap:wrap}
.chip{background:var(--pest-surface-hi);border:1px solid var(--pest-border);
 border-radius:7px;padding:7px 14px;color:var(--pest-text);font-size:12px}
.chip.on{border-color:var(--pest-accent);box-shadow:inset 0 -2px 0 var(--pest-accent)}
.status{background:#16181d;border-left:1px solid var(--pest-border);padding:22px 20px;font-size:12px}
.status h4{margin:0 0 16px;font:11px ui-monospace,monospace;letter-spacing:1.5px;
 color:var(--pest-text-mute);display:flex;justify-content:space-between}
.status .dot{width:7px;height:7px;border-radius:50%;background:#37d67a;box-shadow:0 0 8px #37d67a}
.row{display:flex;justify-content:space-between;padding:7px 0;border-bottom:1px solid rgba(255,255,255,.04)}
.row span{color:var(--pest-text-dim)}.row b{font-weight:600}.row b.g{color:#ffb454}
@media(max-width:900px){.hero{grid-template-columns:1fr}.status{border-left:0;border-top:1px solid var(--pest-border)}.hero h2{font-size:34px}}
"""
    hero = (hero.replace("__N__", str(len(entries)))
                .replace("__IMG__", str(sum(1 for e in entries if e.get("thumb"))))
                .replace("__DATE__", time.strftime("%m-%d", time.gmtime())))
    js = r"""
<script>
const DATA=__DATA__, GROUPS=__GROUPS__;
const esc=s=>(s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const wrap=document.getElementById('sections');
function card(d,i,en,name){
 const thumb=d.thumb?'<img src="../'+d.thumb+'" alt="">':'<div class="ph">'+esc(d.title.slice(0,1))+'</div>';
 return '<a class="card" href="pages/'+d.file+'.html"><div class="thumb">'+thumb+'</div>'+
 '<div class="bd"><div class="no">'+String(i+1).padStart(2,'0')+' <em>'+en+'</em></div>'+
 '<h4>'+esc(d.title)+'</h4><p>'+esc(d.desc||'PEST Wiki 档案条目')+'</p>'+
 '<div class="tags">'+name+'</div></div></a>';
}
function render(list){
 wrap.innerHTML='';
 GROUPS.forEach(g=>{
  const items=list.filter(d=>g.cats.includes(d.cat));
  if(!items.length)return;
  const sec=document.createElement('div');sec.className='sec';sec.id='s'+g.no;
  sec.innerHTML='<div class="sec-h"><span class="no">'+g.no+'</span><h3>'+g.name+
   '</h3><span class="en">'+g.en+' · '+items.length+'</span></div>';
  const cards=document.createElement('div');cards.className='cards';
  items.forEach((d,i)=>cards.insertAdjacentHTML('beforeend',card(d,i,g.en,g.name)));
  sec.appendChild(cards);wrap.appendChild(sec);
 });
}
render(DATA);
// 搜索
const si=document.getElementById('search');
if(si){si.contentEditable='true';si.addEventListener('input',()=>{
 const q=si.textContent.replace('⌕ 搜索 PEST 档案内容…','').trim().toLowerCase();
 render(q?DATA.filter(d=>d.title.toLowerCase().includes(q)||(d.desc||'').toLowerCase().includes(q)):DATA);
});}
</script>
""".replace("__DATA__", data_js).replace("__GROUPS__", groups_js)

    return ("<!DOCTYPE html><html lang=\"zh-Hans\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>PEST/虫害 · 静态镜像</title><style>" + BASE_CSS + hero_extra +
            "</style></head><body>" + topbar(True) +
            '<div class="brand"><div class="logo">✦</div>'
            '<div><h1>PEST/虫害</h1><div class="nav"><b>导航</b> <span>分类</span> <span>探索</span></div></div>'
            '<div class="right"><div class="n">' + str(len(entries)) + '</div><div class="l">个条目</div></div></div>'
            '<div class="wrap">' + hero + '</div>' + js + "</body></html>")


PAGE_EXTRA = r"""
.hero{display:none}
.crumb{max-width:var(--pest-maxw);margin:18px auto 0;padding:0 26px;font-size:12px;color:var(--pest-text-mute)}
.crumb a{color:var(--pest-accent);text-decoration:none}
.detail{max-width:var(--pest-maxw);margin:16px auto 60px;padding:0 26px}
.dh{margin-bottom:18px;border-bottom:1px solid var(--pest-border);padding-bottom:16px}
.dh .tag{font:11px ui-monospace,monospace;letter-spacing:2px;color:var(--pest-accent)}
.dh h1{margin:8px 0 4px;font-size:32px}
.dh .src{font-size:12px;color:var(--pest-text-mute)}
.grid{display:grid;grid-template-columns:300px 1fr;gap:20px}
.panel{background:var(--pest-surface);border:1px solid var(--pest-border);
 border-radius:var(--pest-radius);box-shadow:var(--pest-shadow);overflow:hidden;margin-bottom:18px}
.art{background:var(--pest-surface);border:1px solid var(--pest-border);
 border-radius:var(--pest-radius);overflow:hidden;box-shadow:var(--pest-shadow);align-self:start}
.art img{width:100%;display:block;background:#0e1014}
.panel .ph{padding:18px 20px;border-bottom:1px solid var(--pest-border);
 font:12px ui-monospace,monospace;letter-spacing:1.5px;color:var(--pest-text-dim)}
.flds{padding:8px 20px 18px}
.fld{display:flex;gap:12px;padding:8px 0;border-bottom:1px solid rgba(255,255,255,.04);font-size:13px}
.fld span{color:var(--pest-text-mute);min-width:84px}
.fld b{font-weight:600;color:var(--pest-text)}
.body{padding:18px 22px;color:var(--pest-text-dim)}
.body h2,.body h3{color:var(--pest-text)}
.body h2{font-size:18px;border-bottom:1px solid var(--pest-border);padding-bottom:6px;margin-top:22px}
.body h3{font-size:15px;margin-top:18px}
.body li{margin:4px 0 4px 20px}
.body blockquote{border-left:3px solid var(--pest-accent);padding-left:14px;color:var(--pest-text-dim);margin:12px 0}
.body hr{border:0;border-top:1px solid var(--pest-border);margin:22px 0}
.body img{max-width:100%}
@media(max-width:900px){.grid{grid-template-columns:1fr}}
"""


def build_page(title, fname, src, md, portrait, fields, body_html, cat_name):
    flds = "".join(
        '<div class="fld"><span>%s</span><b>%s</b></div>' % (html.escape(k), md_inline(v))
        for k, v in fields if "立绘" not in k and "图册" not in k
    )
    art = ('<div class="art"><img src="../' + portrait + '" alt="立绘"></div>') if portrait else ""
    profile = ('<div class="panel"><div class="ph">// 基础资料 PROFILE</div>'
               '<div class="flds">' + flds + '</div></div>') if flds else ""
    body = '<div class="panel"><div class="ph">// 档案正文 ARCHIVE</div><div class="body">' + body_html + '</div></div>'
    return ("<!DOCTYPE html><html lang=\"zh-Hans\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>" + html.escape(title) + " - " + SITE_TITLE + "</title><style>" +
            BASE_CSS + PAGE_EXTRA + "</style></head><body>" + topbar(False) +
            '<div class="crumb"><a href="../index.html">镜像首页</a> › ' + html.escape(cat_name) +
            ' › <b>' + html.escape(title) + '</b></div><div class="detail">'
            '<div class="dh"><div class="tag">' + html.escape(cat_name) + ' · ARCHIVE FILE</div>'
            '<h1>' + html.escape(title) + '</h1><div class="src">来源：' + html.escape(src) + '</div></div>'
            '<div class="grid">' + art + '<div>' + profile + body + '</div></div></div></body></html>')


# ------------------------------------------------------------------- main --
def write(path, text):
    full = os.path.join(DOCS, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with io.open(full, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def main():
    os.makedirs(DOCS, exist_ok=True)
    write(".nojekyll", "")

    snapshot = os.environ.get("PEST_SNAPSHOT", "")
    if snapshot and os.path.exists(snapshot):
        print("[离线] 从快照读取：%s" % snapshot)
        all_pages, wikitexts, images = load_snapshot(snapshot)
    else:
        print("[1/5] 拉取页面清单 ...")
        all_pages = list_pages()
        print("[2/5] 拉取正文 ...")
        wikitexts = get_wikitexts([t for _, t in all_pages])
        print("[3/5] 拉取图片清单 ...")
        images = list_images()

    pages = [(pid, t) for pid, t in all_pages
             if t not in EXCLUDE_TITLES and not t.startswith(EXCLUDE_PREFIXES)]
    print("    共 %d 个正文页，导出 %d 个；图片 %d 张" %
          (len(all_pages), len(pages), len(images)))

    print("[4/5] 生成 Markdown / HTML ...")
    entries = []
    for pid, title in pages:
        wt = wikitexts.get(title, "")
        md = wikitext_to_markdown(title, wt)
        fname = "p%d" % pid
        write("%s/%s.md" % (PAGES_SUBDIR, fname), md)
        src = WIKI + urllib.parse.quote(title.replace(" ", "_"))

        fields = re.findall(r"^- \*\*(.+?)\*\*：(.+)$", md, flags=re.M)
        body_md = "\n".join(
            ln for ln in md.split("\n")
            if not re.match(r"^- \*\*.+?\*\*：", ln)
            and not ln.startswith("# ") and not ln.startswith("> 来源")
        )
        body_html = md_to_html(body_md)
        cat = page_cat(wt)
        cat_name = next((g["name"] for g in GROUPS if cat in g["cats"]), cat)
        portrait = page_portrait(title, wt, images)
        desc = first_sentence(md)

        write("%s/%s.html" % (PAGES_SUBDIR, fname),
              build_page(title, fname, src, md, portrait, fields, body_html, cat_name))
        entries.append({"title": title, "file": fname, "src": src, "desc": desc,
                        "cat": cat, "thumb": portrait})

    entries.sort(key=lambda x: x["title"])
    ts = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    write("index.html", build_index(entries, ts))

    llms = ["# " + SITE_TITLE, "",
            "> AI 可读的静态镜像。每个条目同时提供 HTML 与 Markdown 版本。",
            "> 镜像地址由 GitHub Pages 提供，纯静态、无需登录即可访问。", ""]
    for e in entries:
        base = "%s/%s" % (PAGES_SUBDIR, e["file"])
        llms.append("- [%s](%s.html): %s" % (e["title"], base, e["desc"]))
        llms.append("  - Markdown: %s.md" % base)
    llms.append("")
    write("llms.txt", "\n".join(llms))

    with io.open(os.path.join(DOCS, "catalog.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(entries, f, ensure_ascii=False, indent=2)

    print("[5/5] 下载图片 ...")
    assets_dir = os.path.join(DOCS, ASSETS_SUBDIR)
    os.makedirs(assets_dir, exist_ok=True)
    ok = 0
    manifest = []
    for im in images:
        name = im["name"]
        local = os.path.join(assets_dir, name)
        try:
            if not os.path.exists(local):
                data = fetch(im["url"], timeout=30)
                with io.open(local, "wb") as f:
                    f.write(data)
            manifest.append({"name": name, "file": ASSETS_SUBDIR + "/" + urllib.parse.quote(name),
                             "source": im["url"]})
            ok += 1
        except Exception as e:  # noqa
            print("    跳过图片 %s: %s" % (name, e))
            manifest.append({"name": name, "file": None, "source": im["url"]})
    with io.open(os.path.join(DOCS, "images.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    print("    下载 %d/%d 张" % (ok, len(images)))
    print("完成。输出目录：%s" % DOCS)


if __name__ == "__main__":
    main()
