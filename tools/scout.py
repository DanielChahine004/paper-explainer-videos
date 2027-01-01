"""New papers worth a video: fetches what arXiv and a few journals added, keeps those that match your words, and records each decision.
    python tools/scout.py new <folder> [days]                   new matching papers not decided yet, one block each (default 10 days, as papers are often listed days after their date)
    python tools/scout.py decide <folder> <id> yes|no "why"     records the decision; a yes needs a reason of 20 letters or more
    python tools/scout.py log <folder>                          the decisions so far, newest first
<folder> holds interests.json: {"arxiv": [categories], "issn": {journal: issn}, "need": [regex], "words": [regex], "min": 2}. A paper is
listed when it matches one of `need` or at least `min` of `words`. Decisions go to <folder>/seen.jsonl. A source that fails is an error (exit 1)."""
import datetime as dt, html, json, re, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

NS = {"a": "http://www.w3.org/2005/Atom"}


def get(url):
    for k in range(4):
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "paper-scout/0.1"}), timeout=40).read()
        except OSError as e:
            err = e
            time.sleep(4 * (k + 1))
    raise RuntimeError(f"{url.split('?')[0]}: {err}")


PAGE = 500


def pages(page, pause):
    """Every item of a paged source: page(start) -> (items, how many there are in all). Fewer than promised is an error, never a short list."""
    got, total = page(0)
    while len(got) < total:
        time.sleep(pause)
        more, total = page(len(got))
        if not more:
            raise RuntimeError(f"only {len(got)} of {total} papers came back")
        got += more
    return got


def arxiv(cats, since):
    """The papers submitted to these arXiv categories since a date, newest first."""
    q = "(" + " OR ".join("cat:" + c for c in cats) + f") AND submittedDate:[{since:%Y%m%d}0000 TO {dt.date.today():%Y%m%d}2359]"
    def page(start):
        d = ET.fromstring(get("https://export.arxiv.org/api/query?" + urllib.parse.urlencode(
            {"search_query": q, "sortBy": "submittedDate", "sortOrder": "descending", "start": start, "max_results": PAGE})))
        return d.findall("a:entry", NS), int(d.find("{http://a9.com/-/spec/opensearch/1.1/}totalResults").text)
    t = lambda e, n: " ".join((e.find("a:" + n, NS).text or "").split())
    for e in pages(page, 3):       # arXiv asks for 3 s between calls
        i = re.sub(r"v\d+$", "", t(e, "id").split("/abs/")[1])
        yield {"id": "arXiv:" + i, "date": t(e, "published")[:10], "title": t(e, "title"), "abstract": t(e, "summary"),
               "where": "arXiv", "url": "https://arxiv.org/abs/" + i}


def journal(name, issn, since):
    def page(start):
        m = json.loads(get(f"https://api.crossref.org/journals/{issn}/works?" + urllib.parse.urlencode(
            {"filter": f"from-created-date:{since},type:journal-article", "rows": PAGE, "offset": start, "sort": "created",
             "select": "DOI,title,abstract,created"})))["message"]
        return m["items"], m["total-results"]
    for w in pages(page, 1):
        clean = lambda s: " ".join(re.sub(r"<[^>]+>", " ", html.unescape(html.unescape(s))).split())
        yield {"id": "doi:" + w["DOI"].lower(), "date": w["created"]["date-time"][:10], "title": clean((w.get("title") or [""])[0]),
               "abstract": clean(w.get("abstract", "")), "where": name, "url": "https://doi.org/" + w["DOI"]}


def matches(p, cfg):
    s = p["title"] + " " + p["abstract"]
    hit = lambda pats: [x for x in pats if re.search(x, s, re.I)]
    need, words = hit(cfg["need"]), hit(cfg["words"])
    return (need + words) if need or len(words) >= cfg.get("min", 2) else []


def seen(folder):
    f = folder / "seen.jsonl"
    return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("new", "decide", "log"):
        sys.exit(__doc__)
    cmd, folder = sys.argv[1], Path(sys.argv[2])
    done = seen(folder)
    if cmd == "log":
        for d in reversed(done):
            print(d["on"], d["say"].upper().ljust(3), d["id"], "|", d["why"])
    elif cmd == "decide":
        pid, say, why = sys.argv[3:6]
        if say not in ("yes", "no") or (say == "yes" and len(why) < 20):
            sys.exit("scout: say yes or no, and give a yes its reason (20 letters or more)")
        if any(d["id"] == pid for d in done):
            sys.exit(f"scout: {pid} is already decided")
        with open(folder / "seen.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"id": pid, "say": say, "why": why, "on": str(dt.date.today())}, ensure_ascii=False) + "\n")
    else:
        cfg = json.loads((folder / "interests.json").read_text(encoding="utf-8"))
        since = dt.date.today() - dt.timedelta(days=int(sys.argv[3]) if len(sys.argv) > 3 else 10)
        old, titles, failed, total, listed = {d["id"] for d in done}, set(), [], 0, 0
        jobs = [("arXiv", lambda: arxiv(cfg["arxiv"], since))] + [
            (n, lambda n=n, i=i: journal(n, i, since)) for n, i in cfg["issn"].items()]
        with ThreadPoolExecutor(2) as pool:
            running = [(name, pool.submit(lambda job=job: list(job()))) for name, job in jobs]
        for name, future in running:
            try:
                papers = future.result()
            except Exception as e:      # one source down must not hide the others, nor pass for a quiet day
                failed.append(f"{name}: {e}")
                continue
            total += len(papers)
            for p in papers:
                why, key = matches(p, cfg), re.sub(r"\W", "", p["title"].lower())
                if why and p["id"] not in old and key not in titles:
                    titles.add(key)
                    listed += 1
                    print(f"## {p['id']}  {p['date']}  {p['where']}\n{p['title']}\n{p['url']}\n{p['abstract'][:700]}\n")
        print(f"{total} papers since {since}, {listed} to judge")
        if failed:
            sys.exit("scout: SOURCES FAILED\n  " + "\n  ".join(failed))


if __name__ == "__main__":
    main()
