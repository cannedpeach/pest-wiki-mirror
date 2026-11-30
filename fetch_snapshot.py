#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fetch all public pages + images from pest.miraheze.org into snapshot.json.

Runs in GitHub Actions with a clean cloud IP (no Cloudflare challenge).
Uses only the Python standard library.
"""
import io
import json
import os
import time
import urllib.parse
import urllib.request

API = "https://pest.miraheze.org/w/api.php"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36 Edg/158.0.0.0 "
      "pest-wiki-mirror/1.0 (AI-readable static mirror; contact: GitHub @cannedpeach)")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "snapshot.json")


def api(params, retries=4):
    params = dict(params)
    params.update({"format": "json", "formatversion": "2"})
    url = API + "?" + urllib.parse.urlencode(params)
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA,
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            })
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:  # noqa
            last = e
            print("  retry %d/%d: %s" % (i + 1, retries, e))
            time.sleep(2 * (i + 1))
    raise RuntimeError("API fetch failed after %d retries: %s" % (retries, last))


def main():
    print("[1/3] allpages ...")
    all_pages, cont = [], {}
    while True:
        j = api(dict({"action": "query", "list": "allpages",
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
        j = api({"action": "query", "prop": "revisions",
                 "rvprop": "content", "rvslots": "main",
                 "titles": "|".join(titles[i:i + 20])})
        for pg in j["query"]["pages"]:
            rv = pg.get("revisions")
            if rv and rv[0] and "slots" in rv[0]:
                wikitexts[pg["title"]] = rv[0]["slots"]["main"].get("content", "")
    print("    %d wikitexts" % len(wikitexts))

    print("[3/3] images ...")
    images, cont = [], {}
    while True:
        j = api(dict({"action": "query", "list": "allimages",
                      "ailimit": "max", "aiprop": "url|size"}, **cont))
        images.extend({"name": x["name"], "url": x["url"], "size": x["size"]}
                      for x in j["query"]["allimages"])
        if "continue" not in j:
            break
        cont = j["continue"]
    print("    %d images" % len(images))

    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump({"all": all_pages, "wt": wikitexts,
                   "imgs": images, "fetchedAt": int(time.time() * 1000)}, f,
                  ensure_ascii=False)
    print("wrote %s (%d bytes)" % (OUT, os.path.getsize(OUT)))


if __name__ == "__main__":
    main()
