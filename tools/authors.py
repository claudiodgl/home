"""Full author lists for papers whose Google Scholar entry is shortened ("A, B, C, ...").

Scholar blocks automated reads of its per-paper pages, so open bibliographic databases
are asked instead, in this order: DiVA (Swedish universities), OpenAlex, Crossref.

A result is accepted only if the title matches, Claudio is among the authors, and the
authors agree with the ones Scholar does show. Otherwise the next source is tried.
"""
import difflib
import html
import json
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request

SELF = "c linhares"
HEADERS = {"User-Agent": "homepage-publication-updater/1.0"}


def get(url):
    req = urllib.request.Request(url, headers=HEADERS)
    return urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "replace")


def norm(s):
    s = unicodedata.normalize("NFD", html.unescape(re.sub(r"<[^>]+>", "", s or "")).lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", s))


def key(name):
    """First initial + last name: the same identity rule as key() in js/network.js."""
    s = unicodedata.normalize("NFD", name)
    s = "".join(c for c in s if not unicodedata.combining(c))
    t = re.sub(r"\bJr\.?", "", s).replace(".", " ").split()
    return f"{t[0][0]} {t[-1]}".lower() if t else ""


def clean(name):
    name = re.sub(r"[‐‑]", "-", html.unescape(name)).replace(",", " ")
    name = re.sub(r"\s+J[uú]nior$", " Jr.", " ".join(name.split()))
    return name


def split_scholar(authors):
    """(visible names, whether Scholar cut the list)."""
    names = [a.strip() for a in authors.split(",")]
    cut = any(a in ("...", "…") for a in names)
    return [a for a in names if a and a not in ("...", "…")], cut


def accept(title, scholar_authors, found_title, names):
    """The checked author list, or None if this is not (surely) the same paper."""
    a, b = norm(title), norm(found_title)
    if not a or not b or difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() < 0.93:
        return None
    names = [n for n in map(clean, names) if n]
    visible, cut = split_scholar(scholar_authors)
    if len(names) < len(visible) or (not cut and len(names) != len(visible)):
        return None
    # same order as Scholar: where the two disagree on a surname, Scholar's spelling wins,
    # so one person never becomes two nodes
    same = [key(n) == key(v) for n, v in zip(names, visible)]
    if sum(same) < 0.7 * len(visible):
        return None
    names = [n if ok else v for n, v, ok in zip(names, visible, same)] + names[len(visible):]
    if SELF not in map(key, names):
        return None
    return ", ".join(names)


def diva(title):
    q = urllib.parse.quote(json.dumps([[{"titleAll": re.sub(r"[^\w\s-]", " ", title)}]]))
    empty = urllib.parse.quote("[[]]")
    xml = get("https://www.diva-portal.org/smash/export.jsf?format=mods&addFilename=true"
              f"&aq={q}&aqe=[]&aq2={empty}&onlyFullText=false&noOfRows=5"
              "&sortOrder=title_sort_asc&sortOrder2=title_sort_asc")

    def part(tag, s):
        m = re.search(rf"<{tag}>(.*?)</", s, re.S)
        return m.group(1) if m else ""

    for rec in re.findall(r"<mods .*?</mods>", xml, re.S):
        names = []
        for n in re.findall(r'<name type="personal".*?</name>', rec, re.S):
            if not re.search(r"<roleTerm[^>]*>aut<", n):
                continue
            names.append(" ".join(m.group(1) for k in ("given", "family")
                                  if (m := re.search(rf'type="{k}">(.*?)<', n))))
        yield f"{part('title', rec)} {part('subTitle', rec)}", names


def openalex(title):
    q = urllib.parse.quote(re.sub(r"[^\w\s-]", " ", title))
    for w in json.loads(get(f"https://api.openalex.org/works?per-page=5&search={q}"))["results"]:
        yield w.get("title") or "", [a["author"].get("display_name") or "" for a in w["authorships"]]


def crossref(title):
    q = urllib.parse.quote(title)
    for w in json.loads(get(f"https://api.crossref.org/works?rows=5&query.bibliographic={q}"))["message"]["items"]:
        full = " ".join((w.get("title") or [""])[:1] + (w.get("subtitle") or [])[:1])
        names = [f"{a.get('given', '')} {a.get('family', '')}".strip() for a in w.get("author", [])]
        yield full, names
        yield (w.get("title") or [""])[0], names


SOURCES = (("DiVA", diva), ("OpenAlex", openalex), ("Crossref", crossref))


def find(title, scholar_authors):
    """(author list, source name), or (None, None) if no source has the paper."""
    for name, source in SOURCES:
        try:
            for found_title, names in source(title):
                ok = accept(title, scholar_authors, found_title, names)
                if ok:
                    return ok, name
        except (OSError, ValueError, KeyError, TypeError) as e:
            print(f"  {name} unavailable: {e}", file=sys.stderr)
        time.sleep(0.4)
    return None, None
