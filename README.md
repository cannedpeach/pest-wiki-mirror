# PEST Wiki 静态镜像

[PEST Wiki](https://pest.miraheze.org) 的 AI 可读静态镜像，供搜索引擎与联网 AI 检索资料。

镜像地址：**https://cannedpeach.github.io/pest-wiki-mirror/**

## 为什么需要它

原站是 MediaWiki，有 Cloudflare 验证、依赖脚本渲染，联网 AI 和搜索引擎很难直接抓取正文。本仓库把公开的正文导出成纯静态页面：

- `docs/index.html` — 全部条目目录（镜像首页）
- `docs/pages/*.html` — 每个条目的网页版
- `docs/pages/*.md` — 每个条目的 Markdown 版（最适合 AI 读取）
- `docs/llms.txt` — 给 AI 看的站点索引，主流联网 AI 会优先读取
- `docs/catalog.json` — 机器可读的条目清单
- `docs/assets/` — 站内图片

只收录正文页，自动排除测试页、数据页、新建向导；不含登录/评论/聊天等动态数据。

## 如何同步

原站在 Cloudflare 后面，**所有数据中心 IP（包括 GitHub Actions）都会被 403 拦截**，只有真实浏览器能通过验证。因此同步必须在本机完成（本机的 Edge/Chromium 可以过验证）。

在项目目录双击 **`一键同步.bat`** 即可，它会自动：

1. 用浏览器抓取原站全部正文和图片
2. 重新生成静态镜像
3. 提交并推送到本仓库（GitHub Pages 随后自动更新）

需要本机装有 Python 3 和 git。首次运行会自动安装 playwright 依赖。

> 说明：仓库里保留了 `sync.yml`（GitHub Actions），但云端因 Cloudflare 限制无法抓取，实际同步请用上面的本地脚本。

## 文件说明

- `fetch_snapshot.py` — 用浏览器抓取原站数据到 `snapshot.json`
- `build_mirror.py` — 把快照转换成静态镜像（wikitext → Markdown/HTML）
- `sync_local.py` — 本地一键同步主流程
- `一键同步.bat` — 双击入口
