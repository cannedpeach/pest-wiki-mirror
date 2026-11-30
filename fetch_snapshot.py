#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch all public pages + images from pest.miraheze.org into snapshot.json.

The wiki is behind Cloudflare's JS challenge. Plain HTTP clients (urllib/curl)
get 403 from every IP, and in-page fetch/XHR also gets 403 on cloud runners.
A real browser top-level navigation passes the challenge, so we navigate
directly to each API URL and read the JSON from the page body.

Used by GitHub Actions (installs playwright + chromium in the workflow).
"""
import io
import json
import os
import time
import urllib.parse

from playwright.sync_api import sync_playwright

API = "https://pest.miraheze.org/w/api.php"
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "snapshot.json")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0")


def api_url(params):
    params = dict(params)
    params.update({"format": "json", "formatversion": "2"})
    return API + "?" + urllib.parse.urlencode(params)


def goto_json(page, params, tries=15):
    """Navigate to an API URL (top-level) and return parsed JSON."""
    url = api_url(params)
    for attempt in range(tries):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
        except Exception:
            page.wait_for_timeout(1000)
            continue
        for _ in range(15):
            try:
                txt = page.evaluate("() => (document.body ? document.body.innerText : '').trim()")
            except Exception:
                txt = ""
            if txt.startswith("{"):
                try:
                    return json.loads(txt)
                except Exception:
                    pass
            page.wait_for_timeout(1000)
    raise RuntimeError("could not get JSON from API (CF challenge not cleared): " + url[:120])


def launch_browser(pw):
    args = ["--disable-blink-features=AutomationControlled"]
    try:
        return pw.chromium.launch(headless=True, args=args)
    except Exception:
        return pw.chromium.launch(headless=True, channel="msedge", args=args)


def main():
    with sync_playwright() as pw:
        browser = launch_browser(pw)
        context = browser.new_context(user_agent=UA)
        context.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        page = context.new_page()

        print("[1/3] allpages ...")
        all_pages, cont = [], {}
        while True:
            j = goto_json(page, dict({"action": "query", "list": "allpages",
                                      "apnamespace": "0", "aplimit": "max"}, **cont))
            all_pages.extend({"id": x["pageid"], "title": x["title"]}
                             for x in j["query"]["allpages"])
            if "continue" not in j:
                break
            cont = j["continue"]
        print("    %d pages" % len(all_pages))

        print("[2/3] wikitext ...")
        titles = [x["title"] for x in all_pages]
        wikitexts = {}
        for i in range(0, len(titles), 20):
            j = goto_json(page, {"action": "query", "prop": "revisions",
                                 "rvprop": "content", "rvslots": "main",
                                 "titles": "|".join(titles[i:i + 20])})
            for pg in j["query"]["pages"]:
                rv = pg.get("revisions")
                if rv and rv[0] and "slots" in rv[0]:
                    wikitexts[pg["title"]] = rv[0]["slots"]["main"].get("content", "")
            print("    %d/%d" % (min(i + 20, len(titles)), len(titles)))
        print("    %d wikitexts" % len(wikitexts))

        print("[3/3] images ...")
        images, cont = [], {}
        while True:
            j = goto_json(page, dict({"action": "query", "list": "allimages",
                                      "ailimit": "max", "aiprop": "url|size"}, **cont))
            images.extend({"name": x["name"], "url": x["url"], "size": x["size"]}
                          for x in j["query"]["allimages"])
            if "continue" not in j:
                break
            cont = j["continue"]
        print("    %d images" % len(images))

        browser.close()

    data = {"all": all_pages, "wt": wikitexts,
            "imgs": images, "fetchedAt": int(time.time() * 1000)}
    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, ensure_ascii=False)
    print("wrote %s (%d bytes)" % (OUT, os.path.getsize(OUT)))


if __name__ == "__main__":
    main()
