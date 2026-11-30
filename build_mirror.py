#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PEST Wiki -> AI-friendly static mirror.

Pulls all public article pages from pest.miraheze.org through the anonymous
MediaWiki API, converts wikitext into clean Markdown, and writes a static
site (HTML + Markdown + llms.txt + images) into ./docs for GitHub Pages.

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

# Pages that are data / test / wizard / navigation only — not reference material.
EXCLUDE_TITLES = {
    "PEST聊天室数据", "PEST论坛数据", "图库评论", "留言",
    "TEST", "TEST3", "Test", "测试", "家族模板测试", "立绘测试", "示范页",
    "模板中心", "模板工具箱",
}
EXCLUDE_PREFIXES = ("新建",)

USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0 "
              "pest-wiki-mirror/1.0 (AI-readable static mirror; contact: GitHub @cannedpeach)")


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


# -------------------------------------------------------------- collect ---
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
        j = api({
            "action": "query", "prop": "revisions",
            "rvprop": "content", "rvslots": "main",
            "titles": "|".join(batch),
        })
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


# ---------------------------------------------------------- wikitext -> md -
def find_template_end(text, start):
    """start points at the first '{' of '{{'."""
    depth = 0
    i = start
    while i < len(text) - 1:
        if text[i:i + 2] == "{{":
            depth += 1
            i += 2
            continue
        if text[i:i + 2] == "}}":
            depth -= 1
            i += 2
            if depth == 0:
                return i
            continue
        i += 1
    return -1


def parse_template(body):
    """Split template body into (name, named_params, unnamed_params)."""
    parts, cur, depth = [], [], 0
    i = 0
    while i < len(body):
        if body[i:i + 2] == "{{":
            depth += 1
            cur.append(body[i:i + 2]); i += 2; continue
        if body[i:i + 2] == "}}":
            depth -= 1
            cur.append(body[i:i + 2]); i += 2; continue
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
    s = re.sub(r"\{\{[^{}]*\}\}", "", s)            # leftover simple templates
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
    text = wt
    # drop comments first
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    # magic words
    text = re.sub(r"__[A-Z]+__", "", text)

    blocks = []
    i = 0
    buf = []

    def flush():
        if buf:
            blocks.append(("text", "".join(buf).strip("\n")))
            buf.clear()

    while i < len(text):
        if text[i:i + 2] == "{{":
            end = find_template_end(text, i)
            if end < 0:
                buf.append(text[i:]); i = len(text); break
            raw = text[i + 2:end - 2]
            name, named, unnamed = parse_template(raw)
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

    # process text blocks: headings, lists, categories, links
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
                out.append("*%s*" % payload)
                out.append("")
            continue

        lines = []
        for ln in payload.split("\n"):
            if re.match(r"^\s*\[\[(?:分类|Category):", ln):
                continue
            if re.match(r"^\s*(PEST聊天室数据|PEST论坛数据)\s*$", ln):
                continue
            h = re.match(r"^(=+)\s*(.*?)\s*\1\s*$", ln)
            if h:
                level = min(len(h.group(1)) + 1, 6)
                lines.append("#" * level + " " + clean_inline(h.group(2)))
                continue
            m = re.match(r"^(\s*)([*#]+)\s*(.*)$", ln)
            if m:
                indent = "  " * (len(m.group(1)) // 2)
                marker = "-" if "*" in m.group(2) else "1."
                lines.append(indent + marker + " " + clean_inline(m.group(3)))
                continue
            if re.match(r"^\s*-{4,}\s*$", ln):
                lines.append("---")
                continue
            if re.match(r"^\s*\[\[(?:File|文件|Image|图像):", ln, re.I):
                lines.append("![" + clean_inline(ln) + "]")
                continue
            cleaned = clean_inline(ln)
            if cleaned:
                lines.append(cleaned)
        text_out = "\n".join(lines)
        text_out = re.sub(r"\n{3,}", "\n\n", text_out).strip()
        if text_out:
            out.append(text_out)
            out.append("")

    md = "\n".join(out).strip()
    md = re.sub(r"\n{3,}", "\n\n", md)
    header = "# %s\n\n> 来源：[%s](%s)\n\n" % (
        title, title, WIKI + urllib.parse.quote(title.replace(" ", "_"))
    )
    return header + md + "\n"


# -------------------------------------------------------------- rendering -
def md_to_html(md):
    lines = md.split("\n")
    out, para = [], []

    def inline(s):
        s = html.escape(s)
        s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        s = re.sub(r"\*(.+?)\*", r"<em>\1</em>", s)
        s = re.sub(r"!\[([^\]]*)\]\(([^)]+)\)", r'<img alt="\1" src="\2">', s)
        s = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', s)
        return s

    def flush():
        if para:
            out.append("<p>" + "<br>".join(inline(x) for x in para) + "</p>")
            para.clear()

    for ln in lines:
        if not ln.strip():
            flush(); continue
        h = re.match(r"^(#{1,6})\s+(.*)$", ln)
        if h:
            flush()
            lvl = min(len(h.group(1)) + 1, 6)
            out.append("<h%d>%s</h%d>" % (lvl, inline(h.group(2)), lvl))
            continue
        if ln.strip() == "---":
            flush(); out.append("<hr>"); continue
        b = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", ln)
        if b:
            flush()
            indent = "  " * (len(b.group(1)) // 2)
            out.append("%s<li>%s</li>" % (indent, inline(b.group(3))))
            continue
        q = re.match(r"^&gt;\s?(.*)$", ln)
        if q:
            flush(); out.append("<blockquote>%s</blockquote>" % inline(q.group(1))); continue
        para.append(ln)
    flush()
    return "\n".join(out)


PAGE_TPL = """<!DOCTYPE html>
<html lang="zh-Hans">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} - {site}</title>
<style>
body{{max-width:860px;margin:40px auto;padding:0 20px;font:16px/1.75 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;color:#1f2430;background:#fff}}
h1{{font-size:1.9em;border-bottom:2px solid #2f5cff;padding-bottom:10px}}
h2{{font-size:1.35em;margin-top:32px;color:#1b2a6b}}
a{{color:#2f5cff;text-decoration:none}}
blockquote{{color:#666;border-left:3px solid #ccc;margin:12px 0;padding-left:14px}}
img{{max-width:100%;height:auto}}
hr{{border:0;border-top:1px solid #e5e5e5;margin:28px 0}}
nav{{font-size:14px;color:#888;margin-bottom:26px}}
code{{background:#f4f5f7;padding:2px 5px;border-radius:4px}}
</style>
</head>
<body>
<nav><a href="../index.html">← 目录</a> · <a href="{source}">在 wiki 中查看原文</a></nav>
{body}
</body>
</html>
"""

INDEX_TPL = """<!DOCTYPE html>
<html lang="zh-Hans">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{site} · 静态镜像</title>
<style>
body{{max-width:900px;margin:40px auto;padding:0 20px;font:16px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif;color:#1f2430}}
h1{{font-size:2em;border-bottom:2px solid #2f5cff;padding-bottom:10px}}
ul{{columns:2;column-gap:40px;padding-left:20px}}
li{{break-inside:avoid;margin:4px 0}}
a{{color:#2f5cff;text-decoration:none}}
.meta{{color:#888;font-size:14px}}
</style>
</head>
<body>
<h1>{site} · 静态镜像</h1>
<p class="meta">本镜像由 PEST Wiki 自动生成，供搜索引擎与 AI 检索使用。共 {n} 篇条目，最近同步：{ts}。</p>
<ul>
{items}
</ul>
</body>
</html>
"""


def write(path, text):
    full = os.path.join(DOCS, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with io.open(full, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


# ------------------------------------------------------------------- main --
DOCS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs")


def load_snapshot(path):
    with io.open(path, encoding="utf-8") as f:
        d = json.load(f)
    pages = [(x["id"], x["title"]) for x in d["all"]]
    return pages, d["wt"], d["imgs"]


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
             if t not in EXCLUDE_TITLES
             and not t.startswith(EXCLUDE_PREFIXES)]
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
        page_html = PAGE_TPL.format(
            title=html.escape(title), site=SITE_TITLE,
            body=md_to_html(md), source=html.escape(src),
        )
        write("%s/%s.html" % (PAGES_SUBDIR, fname), page_html)
        desc = ""
        body_lines = [l for l in md.split("\n")
                      if l.strip() and not l.startswith("#") and not l.startswith(">")
                      and not l.startswith("- ") and not l.startswith("!")]
        if body_lines:
            desc = re.sub(r"[*\[\]]", "", body_lines[0]).strip()[:90]
        entries.append((title, fname, src, desc))
    entries.sort(key=lambda x: x[0])

    ts = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime())
    items = "\n".join(
        '<li><a href="%s/%s.html">%s</a></li>' % (PAGES_SUBDIR, e[1], html.escape(e[0]))
        for e in entries
    )
    write("index.html", INDEX_TPL.format(site=SITE_TITLE, n=len(entries), items=items, ts=ts))

    llms = [
        "# " + SITE_TITLE,
        "",
        "> AI 可读的静态镜像。每个条目同时提供 HTML 与 Markdown 版本。",
        "> 镜像地址由 GitHub Pages 提供，纯静态、无需登录即可访问。",
        "",
    ]
    for title, fname, src, desc in entries:
        base = "%s/%s" % (PAGES_SUBDIR, fname)
        llms.append("- [%s](%s.html): %s" % (title, base, desc or "PEST Wiki 条目"))
        llms.append("  - Markdown: %s.md" % base)
    llms.append("")
    write("llms.txt", "\n".join(llms))

    with io.open(os.path.join(DOCS, "catalog.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump([{"title": e[0], "file": e[1], "source": e[2], "desc": e[3]} for e in entries],
                  f, ensure_ascii=False, indent=2)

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
