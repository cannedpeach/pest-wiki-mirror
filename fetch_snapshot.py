#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch all public pages + images from pest.miraheze.org into snapshot.json.

The wiki is behind Cloudflare's JS challenge, which blocks plain HTTP clients
(urllib/curl) with 403 from every IP -- including GitHub Actions runners.
A real browser passes the challenge, so we drive headless Chromium with
Playwright and call the MediaWiki API from page context (same-origin).

Used by GitHub Actions (installs playwright + chromium in the workflow).
"""
import io
import json
import os

from playwright.sync_api import sync_playwright

WIKI_ORIGIN = "https://pest.miraheze.org"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "snapshot.json")

# Runs in browser page context: same-origin fetch, carries the CF clearance.
CAPTURE_JS = r"""
async () => {
  const API = '/w/api.php';
  const g = async (params) => {
    const q = new URLSearchParams(Object.assign({format:'json', formatversion:'2'}, params));
    const r = await fetch(API + '?' + q, {credentials:'include'});
    if (!r.ok) throw new Error('HTTP ' + r.status);
    return r.json();
  };
  const all = []; let cont = {};
  for (let i = 0; i < 50; i++) {
    const j = await g(Object.assign({action:'query', list:'allpages', apnamespace:'0', aplimit:'max'}, cont));
    (j.query.allpages || []).forEach(x => all.push({id: x.pageid, title: x.title}));
    if (!j.continue) break;
    cont = j.continue;
  }
  const titles = all.map(x => x.title), wt = {};
  for (let i = 0; i < titles.length; i += 20) {
    const j = await g({action:'query', prop:'revisions', rvprop:'content', rvslots:'main',
                       titles: titles.slice(i, i+20).join('|')});
    (j.query.pages || []).forEach(pg => {
      const rv = pg.revisions;
      if (rv && rv[0] && rv[0].slots) wt[pg.title] = rv[0].slots.main.content || '';
    });
  }
  const imgs = []; cont = {};
  for (let i = 0; i < 50; i++) {
    const j = await g(Object.assign({action:'query', list:'allimages', aplimit:'max', aiprop:'url|size'}, cont));
    (j.query.allimages || []).forEach(x => imgs.push({name:x.name, url:x.url, size:x.size}));
    if (!j.continue) break;
    cont = j.continue;
  }
  return {all, wt, imgs, fetchedAt: Date.now()};
}
"""


def launch_browser(pw):
    try:
        return pw.chromium.launch(headless=True)
    except Exception:
        return pw.chromium.launch(headless=True, channel="msedge")


def main():
    with sync_playwright() as pw:
        browser = launch_browser(pw)
        page = browser.new_page()
        # Visit the wiki first so the browser solves the Cloudflare challenge.
        page.goto(WIKI_ORIGIN + "/w/api.php?action=query&meta=siteinfo&format=json",
                  wait_until="domcontentloaded", timeout=60000)
        # Wait until the API returns JSON (challenge cleared).
        for _ in range(25):
            try:
                ok = page.evaluate("() => !!document.body && document.body.innerText.trim().startsWith('{')")
            except Exception:
                ok = False
            if ok:
                break
            page.wait_for_timeout(1000)
        print("browser ready, capturing snapshot ...")
        data = page.evaluate(CAPTURE_JS)
        browser.close()

    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False)
    print("wrote %s: %d pages, %d wikitexts, %d images (%d bytes)" % (
        OUT, len(data["all"]), len(data["wt"]), len(data["imgs"]), os.path.getsize(OUT)))


if __name__ == "__main__":
    main()
