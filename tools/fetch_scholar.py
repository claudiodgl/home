"""Fetch the Google Scholar profile and write data/scholar.js (+ scholar.json).

Both the citation numbers and the co-authorship network on the page are built from
this one snapshot, so they always agree. The profile list abbreviates long author
lists ("..."), so the full author names are looked up in open databases (tools/authors.py)
and cached in data/scholar_authors.json, so later runs only look up new papers.

Google Scholar has no API and blocks browser (CORS) requests, so the page cannot
read Scholar live. Run this script instead (locally, or from a scheduled GitHub
Action) and commit the output:

    python tools/fetch_scholar.py

Scholar sometimes answers automated requests with a CAPTCHA page; the script then
keeps the last good paper list and only looks up authors that are still missing.
"""
import datetime
import html
import json
import pathlib
import re
import sys
import random
import time
import urllib.request

import authors

USER = "4Cj0tLEAAAAJ"
URL = f"https://scholar.google.com/citations?user={USER}&hl=en&cstart=0&pagesize=100&sortby=citedby"
OUT = pathlib.Path(__file__).resolve().parent.parent / "data"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")


def text(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def parse(page):
    stats = [int(x) for x in re.findall(r'class="gsc_rsb_std">(\d+)<', page)]
    if len(stats) < 6:
        raise ValueError("stats table not found (CAPTCHA or layout change?)")
    years = [int(y) for y in re.findall(r'class="gsc_g_t"[^>]*>(\d{4})<', page)]
    # bars carry their count; years with zero citations have no bar, so match by position via style z-index
    bars = re.findall(r'<a[^>]*class="gsc_g_a"[^>]*style="[^"]*z-index:(\d+)[^"]*"[^>]*>\s*<span class="gsc_g_al">(\d+)</span>', page)
    per_year = {y: 0 for y in years}
    n = len(years)
    for z, c in bars:  # z-index counts down from the most recent year
        idx = n - int(z)
        if 0 <= idx < n:
            per_year[years[idx]] = int(c)
    pubs = []
    for row in re.findall(r'<tr class="gsc_a_tr">(.*?)</tr>', page, re.S):
        t = re.search(r'class="gsc_a_at"[^>]*>(.*?)</a>', row, re.S)
        link = re.search(r'href="(/citations\?view_op=view_citation[^"]+)"', row)
        grays = re.findall(r'<div class="gs_gray">(.*?)</div>', row, re.S)
        cit = re.search(r'class="gsc_a_ac gs_ibl"[^>]*>(\d*)<', row)
        yr = re.search(r'class="gsc_a_h gsc_a_hc gs_ibl">(\d*)<', row)
        pubs.append({
            "title": text(t.group(1)) if t else "",
            "authors": text(grays[0]) if grays else "",
            "venue": text(grays[1]) if len(grays) > 1 else "",
            "year": int(yr.group(1)) if yr and yr.group(1) else None,
            "citations": int(cit.group(1)) if cit and cit.group(1) else 0,
            "url": "https://scholar.google.com" + html.unescape(link.group(1)) if link else None,
        })
    return {
        "profile": f"https://scholar.google.com/citations?user={USER}&hl=en",
        "fetched": datetime.date.today().isoformat(),
        "citations": {"all": stats[0], "since": stats[1]},
        "h_index": {"all": stats[2], "since": stats[3]},
        "i10_index": {"all": stats[4], "since": stats[5]},
        "per_year": per_year,
        "publications": pubs,
    }


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")


def full_authors(url):
    """Authors field of a publication's Scholar page, or None (CAPTCHA, layout change)."""
    page = get(url)
    m = re.search(r'<div class="gsc_oci_field">Authors</div><div class="gsc_oci_value">(.*?)</div>', page, re.S)
    return text(m.group(1)) if m else None


def main():
    try:
        data = parse(get(URL))
    except (ValueError, OSError) as e:
        print("Scholar fetch failed:", e, "- keeping the previous paper list", file=sys.stderr)
        last = OUT / "scholar.json"
        if not last.exists():
            return 1
        data = json.loads(last.read_text(encoding="utf-8"))   # still look up missing authors
    OUT.mkdir(exist_ok=True)
    cache_p = OUT / "scholar_authors.json"
    cache = json.loads(cache_p.read_text(encoding="utf-8")) if cache_p.exists() else {}
    blocked = False
    missing = []
    for p in data["publications"]:
        if not p["url"] or p["url"] in cache:
            continue
        found, source = authors.find(p["title"], p["authors"])
        cut = authors.split_scholar(p["authors"])[1] and p["year"]   # the network skips undated entries
        if not found and cut and not blocked:   # last resort: Scholar's own page, usually blocked
            time.sleep(random.uniform(2.5, 5))
            try:
                found, source = full_authors(p["url"]), "Scholar"
            except OSError:
                found = None
            blocked = not found                 # one refusal is enough, do not keep asking
        if found:
            cache[p["url"]] = found
            print(f"  + {source}: {p['title'][:70]}")
        elif cut:
            missing.append(p["title"])
    for p in data["publications"]:
        p["authors_full"] = cache.get(p["url"])     # None until fetched; the page falls back gracefully
    cache_p.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    js = json.dumps(data, ensure_ascii=False, indent=1)
    (OUT / "scholar.json").write_text(js, encoding="utf-8")
    (OUT / "scholar.js").write_text("window.SCHOLAR = " + js + ";\n", encoding="utf-8")
    print(f"{data['citations']['all']} citations, h={data['h_index']['all']}, "
          f"{len(data['publications'])} publications -> {OUT}")
    for t in missing:   # "::warning::" shows up on the GitHub Actions run page
        print(f"::warning::co-authors cut off by Scholar and found nowhere else "
              f"(retried next run; or add the paper to data/pubs.js): {t}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
