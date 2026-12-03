#!/usr/bin/env python3
"""jobless helper: data-folder location, public job feeds, and seen-jobs dedup. Stdlib only.

  jobless.py where                     print the data folder (exit 2 if not set up)
  jobless.py init --dir PATH           create/choose the data folder, copy the config template
  jobless.py fetch [--hours N|any]     postings from public APIs (lookback; default last month) -> JSON on stdout
  jobless.py threads [--hours N|any]   current "who's hiring" threads (HN, Lobsters, r/devpt) -> JSON
  jobless.py new --results FILE        drop postings already in seen_jobs.json -> JSON on stdout
  jobless.py store --results FILE      add postings to seen_jobs.json
  jobless.py track [--results FILE]    merge scored postings into tracker.json, rebuild jobless-jobs.xlsx
  jobless.py list [filters]            scored roles from tracker.json (or --xlsx FILE), by score -> table
  jobless.py sync --xlsx FILE          pull the Applications tab of a downloaded Drive copy into applications.json
  jobless.py apply TARGET... [--move]  add (or move) Jobs-tab roles, or a new link with --role etc., to Applications
  jobless.py update TARGET --field V   change one Applications row and stamp its Updated date

The data folder holds job-search-config.md, profile.md and seen_jobs.json. Its location is
saved in ~/.config/jobless/config.json so every skill finds it.
"""

import argparse
import html
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LOOKBACK = "1mo"  # used when the config leaves Lookback hours unset
POINTER = Path.home() / ".config" / "jobless" / "config.json"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 Chrome/130 Safari/537.36"


# --- data folder -----------------------------------------------------------

def data_dir():
    try:
        return Path(json.loads(POINTER.read_text())["data_dir"]).expanduser()
    except (OSError, ValueError, KeyError):
        return None


def cmd_where(_):
    d = data_dir()
    if not d:
        print("not set up: run the jobless setup-search skill", file=sys.stderr)
        return 2
    print(d)
    return 0


def cmd_init(args):
    d = Path(args.dir).expanduser().resolve()
    d.mkdir(parents=True, exist_ok=True)
    cfg = d / "job-search-config.md"
    if not cfg.exists():
        shutil.copy(ROOT / "templates" / "job-search-config.md", cfg)
    seen = d / "seen_jobs.json"
    if not seen.exists():
        seen.write_text("{}\n")
    POINTER.parent.mkdir(parents=True, exist_ok=True)
    POINTER.write_text(json.dumps({"data_dir": str(d)}, indent=1) + "\n")
    # Warn when the folder sits inside a git repo without being ignored.
    try:
        import subprocess
        top = subprocess.run(["git", "-C", str(d), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True)
        if top.returncode == 0:
            ign = subprocess.run(["git", "-C", str(d), "check-ignore", "-q", str(cfg)])
            if ign.returncode != 0:
                print(f"warning: {d} is inside git repo {top.stdout.strip()} and NOT gitignored",
                      file=sys.stderr)
    except FileNotFoundError:
        pass
    print(json.dumps({"data_dir": str(d), "config": str(cfg), "seen": str(seen),
                      "profile_exists": (d / "profile.md").exists()}))
    return 0


def need_data_dir():
    d = data_dir()
    if not d:
        sys.exit("jobless is not set up: run the jobless setup-search skill first")
    return d


def load_search_config():
    cfg = parse_config(need_data_dir() / "job-search-config.md")
    if not cfg.get("title keywords"):
        sys.exit("job-search-config.md has no title keywords: run the jobless setup-search skill first")
    return cfg


# --- config ----------------------------------------------------------------

def parse_config(path):
    sections, current = {}, None
    for line in open(path, encoding="utf-8"):
        if line.startswith("## "):
            current = line[3:].strip().lower()
            sections[current] = []
        elif current and line.lstrip().startswith("- "):
            sections[current].append(line.strip()[2:].strip())
    return sections


# --- feeds -----------------------------------------------------------------

def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=25) as r:
        return json.load(r)


def parse_dt(value):
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, tz=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


DESC_LIMIT = 2000  # chars of description kept per posting, for match scoring

# Tech terms looked for in descriptions to fill the "main tech stack" column.
TECH = ["React", "React Native", "Next.js", "TypeScript", "JavaScript", "Node.js", "Vue", "Nuxt", "Angular",
        "Svelte", "Remix", "Redux", "GraphQL", "tRPC", "REST", "HTML", "CSS", "Tailwind", "Storybook", "Vite",
        "Webpack", "Jest", "Cypress", "Playwright", "Express", "NestJS", "Deno", "Bun", "Python", "Django",
        "FastAPI", "Flask", "Ruby", "Rails", "Go", "Golang", "Rust", "Java", "Kotlin", "Scala", "Elixir", "PHP",
        "Laravel", "C#", ".NET", "C++", "Swift", "PostgreSQL", "MySQL", "MongoDB", "Redis", "Kafka",
        "Elasticsearch", "AWS", "GCP", "Azure", "Docker", "Kubernetes", "Terraform", "LLM", "OpenAI", "LangChain",
        "RAG", "MCP", "AI agents", "Machine Learning"]
TECH_RE = [(t, re.compile(r"(?<![\w.])" + re.escape(t) + r"(?![\w])", re.I if len(t) > 3 else 0)) for t in TECH]
SALARY_RE = re.compile(r"(?:[€$£]\s?\d[\d.,]*\s?[kK]?(?:\s?(?:-|–|—|to)\s?[€$£]?\s?\d[\d.,]*\s?[kK]?)?"
                       r"|\d[\d.,]*\s?[kK]?\s?(?:-|–|—|to)\s?\d[\d.,]*\s?[kK]?\s?(?:EUR|USD|GBP|€|\$|£))"
                       r"(?:\s?(?:/|per\s)(?:year|yr|month|mo|hour|hr|annum))?")


def tech_stack(text):
    found = [t for t, rx in TECH_RE if rx.search(text or "")]
    if "Golang" in found and "Go" in found:
        found.remove("Go")
    return found


def find_salary(text):
    """First money figure that looks like pay: a range, a 'k' amount, 10,000+, or a per-hour/month rate."""
    for m in SALARY_RE.finditer(text or ""):
        s = m.group(0).strip().rstrip(".,")
        nums = [float(n.replace(",", "").replace(".", "")) for n in re.findall(r"\d[\d.,]*", s)]
        if re.search(r"-|–|—|to|[kK]\b|/|per\s", s) or (nums and max(nums) >= 10000):
            return s
    return None


def money(low, high, currency, period=""):
    if not low and not high:
        return None
    fmt = lambda v: f"{float(v) / 1000:g}k" if float(v) >= 1000 else f"{float(v):g}"
    rng = " - ".join(fmt(v) for v in (low, high) if v)
    return f"{rng} {currency or ''}{('/' + period) if period else ''}".strip()


REQ_RE = re.compile(r"requirements|qualifications|what you.ll (?:need|bring)|you (?:have|bring|should have)|"
                    r"we.re looking for|must have|tech stack|our stack", re.I)


def trim_description(desc):
    """Keep the opening and, when the text is long, the requirements section where the stack is listed."""
    if len(desc) <= DESC_LIMIT:
        return desc
    m = REQ_RE.search(desc, 300)
    if not m:
        return desc[:DESC_LIMIT]
    return desc[:400].rstrip() + " … " + desc[m.start():m.start() + DESC_LIMIT - 400]


def job(title, company, location, url, posted, portal, description=None, salary=None):
    desc = html_to_text(description) if description and "<" in description else (description or "")
    return {"title": (title or "").strip(), "company": company, "location": location or "",
            "url": url, "posted_at": posted.isoformat() if posted else None, "portal": portal,
            "salary": salary or find_salary(desc), "stack": tech_stack(desc), "description": trim_description(desc)}


def greenhouse(token):
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs")
    out = []
    for j in data.get("jobs", []):
        row = job(j.get("title"), j.get("company_name") or token, (j.get("location") or {}).get("name"),
                  j.get("absolute_url"), parse_dt(j.get("first_published") or j.get("updated_at")), "greenhouse")
        row["_detail"] = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs/{j.get('id')}"
        out.append(row)
    return out


def enrich_greenhouse(row):
    """The board list has no descriptions; fetch them only for the postings that passed the filters."""
    content = html.unescape(get_json(row.pop("_detail")).get("content") or "")
    row.update({k: v for k, v in job(row["title"], row["company"], row["location"], row["url"], None,
                                     "greenhouse", content).items() if k in ("salary", "stack", "description")})


def lever(slug):
    out = []
    for j in get_json(f"https://api.lever.co/v0/postings/{slug}?mode=json"):
        cat = j.get("categories") or {}
        loc = ", ".join(filter(None, [cat.get("location"), j.get("workplaceType")]))
        sr = j.get("salaryRange") or {}
        desc = " ".join([j.get("descriptionPlain") or ""] + [l.get("content") or "" for l in j.get("lists") or []])
        out.append(job(j.get("text"), slug, loc, j.get("hostedUrl"), parse_dt(j.get("createdAt")), "lever", desc,
                       money(sr.get("min"), sr.get("max"), sr.get("currency"), (sr.get("interval") or "").replace("per-", ""))))
    return out


def ashby(slug):
    out = []
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
    for j in data.get("jobs", []):
        if j.get("isListed") is False:
            continue
        loc = ", ".join(filter(None, [j.get("location"), "Remote" if j.get("isRemote") else None,
                                      *[s.get("location") for s in j.get("secondaryLocations") or []]]))
        comp = (j.get("compensation") or {}).get("compensationTierSummary")
        out.append(job(j.get("title"), slug, loc, j.get("jobUrl"), parse_dt(j.get("publishedAt")), "ashby",
                       j.get("descriptionPlain"), comp))
    return out


def himalayas(query):
    data = get_json(f"https://himalayas.app/jobs/api/search?q={urllib.parse.quote(query)}&sort=recent")
    return [job(j.get("title"), j.get("companyName"),
                ", ".join(j.get("locationRestrictions") or []) or "Remote (worldwide)",
                j.get("applicationLink") or j.get("guid"), parse_dt(j.get("pubDate")), "himalayas",
                j.get("description"), money(j.get("minSalary"), j.get("maxSalary"), j.get("currency"),
                                            "yr" if j.get("salaryPeriod") == "annual" else j.get("salaryPeriod")))
            for j in data.get("jobs", [])]


def remotive(query):
    data = get_json(f"https://remotive.com/api/remote-jobs?search={urllib.parse.quote(query)}")
    return [job(j.get("title"), j.get("company_name"), j.get("candidate_required_location") or "Remote (worldwide)",
                j.get("url"), parse_dt(j.get("publication_date")), "remotive", j.get("description"),
                j.get("salary") or None) for j in data.get("jobs", [])]


def landingjobs(_):
    out = []
    for offset in range(0, 500, 50):
        page = get_json(f"https://landing.jobs/api/v1/jobs?limit=50&offset={offset}")
        if not page:
            break
        for j in page:
            locs = ", ".join(f"{l.get('city')}, {l.get('country_code')}" for l in j.get("locations") or [])
            if j.get("remote"):
                locs = ("Remote; " + locs) if locs else "Remote"
            desc = " ".join(filter(None, [", ".join(j.get("tags") or []), j.get("role_description"),
                                          j.get("main_requirements"), j.get("nice_to_have")]))
            out.append(job(j.get("title"), None, locs, j.get("url"), parse_dt(j.get("published_at")), "landingjobs",
                           desc, money(j.get("gross_salary_low"), j.get("gross_salary_high"), j.get("currency_code"), "yr")))
    return out


# --- "who's hiring" threads --------------------------------------------------
# Monthly/quarterly community threads where each top-level comment is one posting in free text.
# The helper finds the current thread and returns its comments; the skill extracts the rows.

class Blocked(Exception):
    """The site refused plain HTTP (bot wall / HTML instead of JSON)."""


def get_json_or_block(url):
    req = urllib.request.Request(url, headers={"User-Agent": "jobless-job-search/1.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            body = r.read()
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403, 429):
            raise Blocked(f"HTTP {exc.code}") from exc
        raise
    try:
        return json.loads(body)
    except ValueError:
        raise Blocked("got HTML instead of JSON") from None


def html_to_text(s):
    s = re.sub(r"<(br|/p|p|/li)\b[^>]*>", "\n", s or "", flags=re.I)
    s = re.sub(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', lambda m: m.group(2) if m.group(2) in m.group(1)
               else f"{m.group(2)} ({m.group(1)})", s, flags=re.I | re.S)
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\n{2,}", "\n", html.unescape(s)).strip()


def pick_threads(threads, hours):
    """Newest thread, plus the one before it while the lookback still reaches back into it."""
    threads = sorted(threads, key=lambda t: t["posted_at"], reverse=True)[:2]
    if len(threads) == 2 and hours and parse_dt(threads[0]["posted_at"]) > datetime.now(timezone.utc) - timedelta(hours=hours):
        return threads
    return threads[:1]


def hn_hiring(hours):
    hits = get_json("https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&hitsPerPage=10")["hits"]
    found = [{"id": h["objectID"], "title": h["title"], "posted_at": h["created_at"],
              "url": f"https://news.ycombinator.com/item?id={h['objectID']}"}
             for h in hits if re.match(r"Ask HN: Who is hiring\?", h.get("title") or "")]
    out = []
    for t in pick_threads(found, hours):
        tree = get_json(f"https://hn.algolia.com/api/v1/items/{t['id']}")
        t["comments"] = [{"author": c.get("author"), "posted_at": c.get("created_at"),
                          "url": f"https://news.ycombinator.com/item?id={c['id']}", "text": html_to_text(c.get("text"))}
                         for c in tree.get("children", []) if c.get("text")]
        out.append(t)
    return out


def lobsters_hiring(hours):
    # daily.dev's "Who's hiring? Qn YYYY" posts link to this Lobsters thread; the postings live there.
    found = []
    for page in ("https://lobste.rs/t/job.json", "https://lobste.rs/t/job/page/2.json"):
        for s in get_json(page):
            if re.fullmatch(r"Who's hiring\? Q[1-4] \d{4}", s.get("title") or "", re.I):
                found.append({"id": s["short_id"], "title": s["title"], "posted_at": s["created_at"],
                              "url": s["short_id_url"]})
        if len(found) >= 2:
            break
    out = []
    for t in pick_threads(found, hours):
        story = get_json(f"https://lobste.rs/s/{t['id']}.json")
        t["comments"] = [{"author": c.get("commenting_user"), "posted_at": c.get("created_at"),
                          "url": c.get("short_id_url") or f"https://lobste.rs/c/{c['short_id']}",
                          "text": html_to_text(c.get("comment"))}
                         for c in story.get("comments", [])
                         if not c.get("parent_comment") and not c.get("is_deleted")]
        out.append(t)
    return out


DEVPT_TITLE = "Quem está a contratar? ({:%m/%Y})"


def devpt_hiring(hours):
    q = urllib.parse.quote('title:"Quem está a contratar"')
    try:
        data = get_json_or_block(f"https://www.reddit.com/r/devpt/search.json?q={q}&restrict_sr=on&sort=new&limit=10")
    except Blocked as exc:
        # Reddit often refuses non-browser clients: hand the lookup to the skill's browser step.
        now = datetime.now(timezone.utc)
        return [{"title": DEVPT_TITLE.format(now), "status": "needs_browser", "reason": str(exc),
                 "browser_url": "https://www.reddit.com/r/devpt/search/?q=%22Quem+est%C3%A1+a+contratar%22&sort=new"}]
    found = [{"id": p["data"]["id"], "title": p["data"]["title"],
              "posted_at": datetime.fromtimestamp(p["data"]["created_utc"], tz=timezone.utc).isoformat(),
              "url": "https://www.reddit.com" + p["data"]["permalink"]}
             for p in data.get("data", {}).get("children", [])
             if re.match(r"Quem est[aá] a contratar\?", p["data"].get("title") or "", re.I)]
    out = []
    for t in pick_threads(found, hours):
        listing = get_json_or_block(f"https://www.reddit.com/comments/{t['id']}.json?limit=500&depth=1&sort=new")
        t["comments"] = [{"author": c["data"].get("author"),
                          "posted_at": datetime.fromtimestamp(c["data"]["created_utc"], tz=timezone.utc).isoformat(),
                          "url": "https://www.reddit.com" + c["data"]["permalink"], "text": c["data"].get("body") or ""}
                         for c in listing[1]["data"]["children"]
                         if c.get("kind") == "t1" and c["data"].get("body") not in (None, "[deleted]", "[removed]")]
        out.append(t)
    return out


THREAD_SOURCES = {"hn_hiring": hn_hiring, "lobsters_hiring": lobsters_hiring, "devpt_hiring": devpt_hiring}
THREAD_TEXT_LIMIT = 500  # chars per posting; the first lines carry company, role and location


def cmd_threads(args):
    cfg = load_search_config()
    hours = parse_hours(args.hours if args.hours is not None else (cfg.get("lookback hours") or [""])[0])
    include = [k.lower() for k in cfg.get("title keywords", [])]
    enabled = {}
    for line in cfg.get("sources", []):
        m = re.match(r"(\w+):\s*(on|off)", line, re.I)
        if m:
            enabled[m.group(1).lower()] = m.group(2).lower() == "on"
    cutoff = datetime.now(timezone.utc) - timedelta(hours=hours) if hours else None

    def run(name):
        try:
            return name, THREAD_SOURCES[name](hours), None
        except Exception as exc:
            return name, [], f"{type(exc).__name__}: {exc}"

    names = [n for n in THREAD_SOURCES if enabled.get(n, True)]
    with ThreadPoolExecutor(max_workers=len(names) or 1) as pool:
        results = list(pool.map(run, names))

    out = []
    for name, threads, err in results:
        if err:
            out.append({"source": name, "status": "error", "error": err})
            print(f"{name}: error {err}", file=sys.stderr)
            continue
        if not threads:
            out.append({"source": name, "status": "not_found"})
            print(f"{name}: no thread found", file=sys.stderr)
        for t in threads:
            t["source"] = name
            if t.get("status") == "needs_browser":
                out.append(t)
                print(f"{name}: blocked ({t['reason']}), read it in the browser", file=sys.stderr)
                continue
            comments = t.pop("comments", [])
            # Every posting in the newest thread is current (seen_jobs.json hides repeats); an older
            # thread only contributes postings inside the lookback.
            older = any(o["source"] == name and o.get("status") == "ok" for o in out)
            kept = []
            for c in comments:
                posted = parse_dt(c["posted_at"])
                if older and cutoff and (posted is None or posted < cutoff):
                    continue
                if include and not any(k in c["text"].lower() for k in include):
                    continue
                c["stack"], c["salary"] = tech_stack(c["text"]), find_salary(c["text"])
                if len(c["text"]) > THREAD_TEXT_LIMIT:
                    c["text"] = c["text"][:THREAD_TEXT_LIMIT].rstrip() + " …"
                kept.append(c)
            t.pop("id", None)
            if older and not kept:
                continue
            t.update(status="ok", comments_total=len(comments), comments=kept)
            out.append(t)
            print(f"{name}: {t['title']} - {len(comments)} postings, {len(kept)} matching keywords"
                  + (" in the lookback" if older else ""),
                  file=sys.stderr)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


def parse_hours(value):
    """'24', '24h', '7d', '2w', '1mo' -> hours; 'any' -> None (no limit); unset -> DEFAULT_LOOKBACK."""
    v = str(value or "").strip().lower() or DEFAULT_LOOKBACK
    if v in ("any", "any time", "anytime", "none", "all", "0"):
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(h|hours?|d|days?|w|weeks?|mo|months?)?", v)
    if not m:
        sys.exit(f"invalid lookback {value!r}: use hours (24), days (7d), weeks (2w), months (1mo) or 'any'")
    n, unit = float(m.group(1)), (m.group(2) or "h")[0]
    return n * {"h": 1, "d": 24, "w": 168, "m": 720}[unit] or None


def cmd_fetch(args):
    cfg = load_search_config()
    hours = parse_hours(args.hours if args.hours is not None else (cfg.get("lookback hours") or [""])[0])
    include = [k.lower() for k in cfg.get("title keywords", [])]
    exclude = [k.lower() for k in cfg.get("exclude title words", [])]
    locs = [k.lower() for k in cfg.get("allowed locations", [])]
    bad_locs = [k.lower() for k in cfg.get("excluded locations", [])]
    enabled = {}
    for line in cfg.get("sources", []):
        m = re.match(r"(\w+):\s*(on|off)", line, re.I)
        if m:
            enabled[m.group(1).lower()] = m.group(2).lower() == "on"
    on = lambda s: enabled.get(s, True)
    queries = cfg.get("api search terms") or cfg["title keywords"]

    tasks = []
    for name, fn, key in (("greenhouse", greenhouse, "greenhouse boards"), ("lever", lever, "lever boards"),
                          ("ashby", ashby, "ashby boards")):
        if on(name):
            tasks += [(name, fn, t) for t in cfg.get(key, [])]
    for name, fn in (("himalayas", himalayas), ("remotive", remotive)):
        if on(name):
            tasks += [(name, fn, q) for q in queries]
    if on("landingjobs"):
        tasks.append(("landingjobs", landingjobs, None))

    def run(task):
        source, fn, arg = task
        try:
            return source, arg, fn(arg), None
        except Exception as exc:
            return source, arg, [], f"{type(exc).__name__}: {exc}"

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(run, tasks))

    # Remotive's public API publishes listings ~24h late, so it gets an extra day.
    windows = {"remotive": hours + 24} if hours else {}
    now = datetime.now(timezone.utc)
    seen, kept, summary, errors = set(), [], {}, []
    for source, arg, jobs, err in results:
        if err:
            errors.append(f"{source}:{arg} -> {err}")
        s = summary.setdefault(source, {"fetched": 0, "kept": 0})
        s["fetched"] += len(jobs)
        cutoff = now - timedelta(hours=windows.get(source, hours)) if hours else None
        for j in jobs:
            t, loc = j["title"].lower(), j["location"].lower()
            posted = parse_dt(j["posted_at"])
            if not j["url"] or (cutoff and (posted is None or posted < cutoff)):
                continue
            if not any(k in t for k in include) or any(k in t for k in exclude):
                continue
            if any(k in loc for k in bad_locs):
                continue
            if loc and locs and not any(re.search(r"\b" + re.escape(k) + r"\b", loc) for k in locs):
                continue
            key = j["url"].rstrip("/")
            if key not in seen:
                seen.add(key)
                s["kept"] += 1
                kept.append(j)

    details = [j for j in kept if "_detail" in j]
    def detail(j):
        try:
            enrich_greenhouse(j)
        except Exception as exc:
            j.pop("_detail", None)
            errors.append(f"greenhouse detail {j['url']} -> {type(exc).__name__}: {exc}")
    with ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(detail, details))

    kept.sort(key=lambda j: j["posted_at"] or "", reverse=True)
    print(json.dumps(kept, ensure_ascii=False, indent=1))
    print(f"window: last {hours:g}h (remotive {hours + 24:g}h)" if hours else "window: any time", file=sys.stderr)
    for src, s in summary.items():
        print(f"{src}: fetched {s['fetched']}, kept {s['kept']}", file=sys.stderr)
    for e in errors:
        print("error: " + e, file=sys.stderr)
    return 0


# --- seen-jobs dedup -------------------------------------------------------

def norm(s):
    return re.sub(r"\s+", " ", (s or "")).strip().casefold()


def load_seen(d):
    try:
        return json.loads((d / "seen_jobs.json").read_text())
    except (OSError, ValueError):
        return {}


def canonical_url(url):
    """Drop tracking params and repeats but keep ids that live in the query (HN item?id=, Greenhouse gh_jid=)."""
    u = urllib.parse.urlsplit(url.strip())
    params, seen = [], set()
    for k, v in urllib.parse.parse_qsl(u.query, keep_blank_values=True):
        if k.lower().startswith("utm_") or k.lower() in ("ref", "source", "trk", "refid", "trackingid") or (k, v) in seen:
            continue
        seen.add((k, v))
        params.append((k, v))
    return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path.rstrip("/"), urllib.parse.urlencode(params), ""))


def ident(j):
    return canonical_url(j["url"]), f"{norm(j.get('company'))}|{norm(j.get('title'))}"


def cmd_new(args):
    seen = load_seen(need_data_dir())
    urls = set(seen)
    pairs = {f"{norm(v.get('company'))}|{norm(v.get('title'))}" for v in seen.values()}
    jobs = json.loads(Path(args.results).read_text())
    fresh, dropped = [], 0
    for j in jobs:
        url, pair = ident(j)
        # A null company can't prove a duplicate by title alone.
        if url in urls or (j.get("company") and pair in pairs):
            dropped += 1
            continue
        urls.add(url)
        if j.get("company"):
            pairs.add(pair)
        fresh.append(j)
    print(json.dumps(fresh, ensure_ascii=False, indent=1))
    print(f"new: {len(fresh)}, already seen: {dropped}", file=sys.stderr)
    return 0


def cmd_store(args):
    d = need_data_dir()
    seen = load_seen(d)
    today = datetime.now().date().isoformat()
    added = 0
    for j in json.loads(Path(args.results).read_text()):
        url, _ = ident(j)
        if url not in seen:
            seen[url] = {"title": j.get("title"), "company": j.get("company"), "portal": j.get("portal"),
                         "fit": j.get("fit"), "posted_at": j.get("posted_at"), "first_seen": today}
            added += 1
    tmp = d / "seen_jobs.json.tmp"
    tmp.write_text(json.dumps(seen, ensure_ascii=False, indent=1) + "\n")
    os.replace(tmp, d / "seen_jobs.json")
    print(f"stored {added} (total {len(seen)})")
    return 0


# --- scored tracker + .xlsx ---------------------------------------------------
# tracker.json in the data folder keeps every scored posting across runs (deduped by URL);
# jobless-jobs.xlsx is rebuilt from it, sorted by match score, for upload to Google Drive.

TRACKER_COLUMNS = [  # (header, key, width)
    ("#", "n", 5), ("Score", "score", 8), ("Role", "title", 40), ("Company", "company", 22), ("Main tech stack", "stack", 34),
    ("Work mode", "work_mode", 11), ("Location", "location", 28), ("Salary", "salary", 22), ("Link", "url", 36), ("Score note", "note", 70),
    ("Source", "portal", 12), ("Posted", "posted_at", 11), ("Added", "first_seen", 11),
]
SCORE_PARTS = {"score_stack": 40, "score_soft": 15, "score_location": 25, "score_seniority": 20}


def xml_escape(v):
    return html.escape(str(v), quote=True).replace("\n", "&#10;")


def col_name(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


# Applications tab: typed by the user in Drive, carried over between runs (see `sync`).
APP_COLUMNS = [  # (header, key, width) - layout follows the user's own application-process sheet
    ("#", "n", 5), ("Score", "score", 8), ("Role", "role", 40), ("Company", "company", 24), ("Recruiter/HR", "recruiter", 20),
    ("Requirements", "requirements", 40), ("Type", "type", 22), ("Salary", "salary", 16),
    ("Status", "status", 16), ("Link", "url", 36), ("Notes", "notes", 50), ("Updated", "updated", 11),
]
APP_STATUSES = [  # (status, fill) - pipeline order; the legend and dropdown use this list
    ("To apply", "FFE8EAED"), ("Applied", "FFCFE2F3"), ("Meet Recruiter", "FFF1C232"),
    ("Meet & Greet", "FFFFE599"), ("Exercise", "FF6D9EEB"), ("Technical", "FFE69138"),
    ("Final", "FF8E7CC3"), ("Offer", "FF6AA84F"), ("Rejected", "FFE06666"), ("Canceled", "FFB7B7B7"),
]
SHEET_JOBS, SHEET_APPS = "Jobs", "Applications"
# Score colours on the Jobs tab, as conditional formatting so they follow the value when rows are rewritten
# in place in the Google Sheet: (Sheets formula on B2, fill).
SCORE_BANDS = [('AND(ISNUMBER(B2),B2>=75)', "FFB7E1CD"), ('AND(ISNUMBER(B2),B2>=55,B2<75)', "FFFCE8B2"),
               ('AND(ISNUMBER(B2),B2<55)', "FFF4C7C3")]
NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def _styles_xml():
    fills = ['<fill><patternFill patternType="none"/></fill>', '<fill><patternFill patternType="gray125"/></fill>']
    solid = lambda rgb: f'<fill><patternFill patternType="solid"><fgColor rgb="{rgb}"/><bgColor rgb="{rgb}"/></patternFill></fill>'
    fills += [solid(c) for c in ("FF434343", "FFB7E1CD", "FFFCE8B2", "FFF4C7C3")]  # 2 header, 3-5 score bands
    status_fill0 = len(fills)
    fills += [solid(c) for _, c in APP_STATUSES]
    xfs = ['<xf/>',  # 0 default
           '<xf fontId="1" fillId="2" applyFont="1" applyFill="1"/>',  # 1 header (white on dark grey)
           '<xf applyAlignment="1"><alignment vertical="top" wrapText="1"/></xf>',  # 2 body
           '<xf fontId="2" fillId="3" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="center" vertical="top"/></xf>',
           '<xf fontId="2" fillId="4" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="center" vertical="top"/></xf>',
           '<xf fontId="2" fillId="5" applyFont="1" applyFill="1" applyAlignment="1"><alignment horizontal="center" vertical="top"/></xf>',
           '<xf fontId="3" applyFont="1" applyAlignment="1"><alignment vertical="top"/></xf>']  # 6 link
    legend0 = len(xfs)
    xfs += [f'<xf fillId="{status_fill0 + i}" applyFill="1"/>' for i in range(len(APP_STATUSES))]
    dxfs = "".join(f'<dxf><fill><patternFill patternType="solid"><fgColor rgb="{c}"/><bgColor rgb="{c}"/></patternFill></fill></dxf>'
                   for _, c in APP_STATUSES)
    band_dxfs = "".join(f'<dxf><font><b/></font><fill><patternFill patternType="solid"><fgColor rgb="{c}"/><bgColor rgb="{c}"/></patternFill></fill></dxf>'
                        for _, c in SCORE_BANDS)
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<styleSheet xmlns="{NS_MAIN}">'
            '<fonts count="4"><font><sz val="11"/><name val="Calibri"/></font>'
            '<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font>'
            '<font><b/><sz val="11"/><name val="Calibri"/></font>'
            '<font><u/><sz val="11"/><color rgb="FF1155CC"/><name val="Calibri"/></font></fonts>'
            f'<fills count="{len(fills)}">{"".join(fills)}</fills>'
            '<borders count="1"><border/></borders><cellStyleXfs count="1"><xf/></cellStyleXfs>'
            f'<cellXfs count="{len(xfs)}">{"".join(xfs)}</cellXfs>'
            f'<dxfs count="{len(APP_STATUSES) + len(SCORE_BANDS)}">{dxfs}{band_dxfs}</dxfs></styleSheet>'), legend0


def _cell(ref, v, style=2):
    if v in (None, ""):
        return ""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return f'<c r="{ref}" s="{style}"><v>{v}</v></c>'
    return f'<c r="{ref}" t="inlineStr" s="{style}"><is><t xml:space="preserve">{xml_escape(v)}</t></is></c>'


def _link(ref, url):
    if not url:
        return ""
    # Plain URL text, not a HYPERLINK formula: Google Sheets links it, and reading the tab back gives the URL.
    return f'<c r="{ref}" t="inlineStr" s="6"><is><t xml:space="preserve">{xml_escape(url)}</t></is></c>'


def _sheet_xml(columns, rows, cell_fn, extra_cols=(), tail=""):
    last = col_name(len(columns) - 1)
    out = [f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="{NS_MAIN}">'
           '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" '
           'state="frozen"/></sheetView></sheetViews><cols>']
    for i, (_, _, w) in enumerate(list(columns) + list(extra_cols)):
        out.append(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>')
    out.append("</cols><sheetData>")
    for r, cells in enumerate(cell_fn(), start=1):
        out.append(f'<row r="{r}">{"".join(cells)}</row>')
    out.append(f'</sheetData><autoFilter ref="A1:{last}{max(len(rows) + 1, 1)}"/>{tail}</worksheet>')
    return "".join(out)


def write_xlsx(path, rows, apps=()):
    """Two-tab .xlsx (stdlib only). Jobs: scored postings, rebuilt every run. Applications: the user's
    process tracker (status dropdown + colours + legend), written back from applications.json."""
    import zipfile
    styles, legend0 = _styles_xml()

    def job_cells():
        yield [_cell(f"{col_name(i)}1", h, 1) for i, (h, _, _) in enumerate(TRACKER_COLUMNS)]
        for r, row in enumerate(rows, start=2):
            cells = []
            for i, (_, key, _) in enumerate(TRACKER_COLUMNS):
                ref, v = f"{col_name(i)}{r}", row.get(key)
                if key == "score":
                    band = 3 if (v or 0) >= 75 else 4 if (v or 0) >= 55 else 5
                    cells.append(f'<c r="{ref}" s="{band}"><v>{int(v or 0)}</v></c>')
                elif key == "url":
                    cells.append(_link(ref, v))
                else:
                    cells.append(_cell(ref, str(v)[:10] if key in ("posted_at", "first_seen") and v else v))
            yield cells

    apps = list(apps)
    legend_col = len(APP_COLUMNS) + 1  # one empty column, then the legend

    def app_cells():
        n = max(len(apps) + 1, len(APP_STATUSES) + 1)
        for r in range(1, n + 1):
            if r == 1:
                cells = [_cell(f"{col_name(i)}1", h, 1) for i, (h, _, _) in enumerate(APP_COLUMNS)]
            elif r - 2 < len(apps):
                a = dict(apps[r - 2], n=r - 1)  # '#' is always the row's position, renumbered on every save
                cells = [_link(f"{col_name(i)}{r}", a.get(k)) if k == "url" else _cell(f"{col_name(i)}{r}", a.get(k))
                         for i, (_, k, _) in enumerate(APP_COLUMNS)]
            else:
                cells = []
            ref = f"{col_name(legend_col)}{r}"
            if r == 1:
                cells.append(_cell(ref, "Status legend", 1))
            elif r - 2 < len(APP_STATUSES):
                cells.append(_cell(ref, APP_STATUSES[r - 2][0], legend0 + r - 2))
            yield cells

    band0 = len(APP_STATUSES)
    job_tail = ('<conditionalFormatting sqref="B2:B1000">' + "".join(  # score is column B on both tabs
        f'<cfRule type="expression" dxfId="{band0 + i}" priority="{i + 1}"><formula>{xml_escape(f)}</formula></cfRule>'
        for i, (f, _) in enumerate(SCORE_BANDS)) + '</conditionalFormatting>')
    status_col = col_name([k for _, k, _ in APP_COLUMNS].index("status"))
    rng = f"{status_col}2:{status_col}1000"
    rules = "".join(f'<cfRule type="cellIs" dxfId="{i}" priority="{i + 1 + len(SCORE_BANDS)}" operator="equal"><formula>"{xml_escape(s)}"</formula></cfRule>'
                    for i, (s, _) in enumerate(APP_STATUSES))
    dv_list = ",".join(s for s, _ in APP_STATUSES).replace("&", "&amp;")
    tail = (job_tail + f'<conditionalFormatting sqref="{rng}">{rules}</conditionalFormatting>'
            f'<dataValidations count="1"><dataValidation type="list" allowBlank="1" showErrorMessage="0" sqref="{rng}">'
            f'<formula1>"{dv_list}"</formula1></dataValidation></dataValidations>')
    # conditionalFormatting must come after autoFilter and before dataValidations: _sheet_xml appends tail after autoFilter.
    extra = [("", "", 3), ("Status legend", "", 16)]
    sheets = [
        (SHEET_JOBS, _sheet_xml(TRACKER_COLUMNS, rows, job_cells, tail=job_tail)),
        (SHEET_APPS, _sheet_xml(APP_COLUMNS, apps, app_cells, extra, tail)),
    ]
    ct = "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                 for i in range(1, len(sheets) + 1))
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>' + ct + '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="{NS_MAIN}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
            + "".join(f'<sheet name="{n}" sheetId="{i}" r:id="rId{i}"/>' for i, (n, _) in enumerate(sheets, 1))
            + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, len(sheets) + 1))
            + f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": styles,
    }
    for i, (_, xml) in enumerate(sheets, 1):
        files[f"xl/worksheets/sheet{i}.xml"] = xml
    tmp = Path(str(path) + ".tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in files.items():
            z.writestr(name, body)
    os.replace(tmp, path)


def guess_work_mode(location):
    loc = (location or "").lower()
    if "hybrid" in loc:
        return "Hybrid"
    if "remote" in loc or "anywhere" in loc or "worldwide" in loc:
        return "Remote"
    if "onsite" in loc or "on-site" in loc or "in office" in loc:
        return "On-site"
    return ""


def cmd_track(args):
    d = need_data_dir()
    tracker_path = d / "tracker.json"
    try:
        tracker = json.loads(tracker_path.read_text())
    except (OSError, ValueError):
        tracker = {}
    today = datetime.now().date().isoformat()
    added = updated = 0
    for j in json.loads(Path(args.results).read_text()) if args.results else []:
        missing = [k for k in ("title", "url", "note", *SCORE_PARTS) if j.get(k) in (None, "")]
        if missing:
            print(f"skipped {j.get('url')}: missing {', '.join(missing)}", file=sys.stderr)
            continue
        for k, cap in SCORE_PARTS.items():
            j[k] = max(0, min(cap, int(round(float(j[k])))))
        j["score"] = sum(j[k] for k in SCORE_PARTS)
        if isinstance(j.get("stack"), list):
            j["stack"] = ", ".join(j["stack"])
        places = [x.strip() for x in (j.get("location") or "").split(",")]
        if len(places) > 6:  # Himalayas lists every allowed country
            j["location"] = ", ".join(places[:5]) + f" +{len(places) - 5} more"
        if not j.get("work_mode"):
            j["work_mode"] = guess_work_mode(j.get("location"))
        url, _ = ident(j)
        row = {k: j.get(k) for k in [c[1] for c in TRACKER_COLUMNS] + list(SCORE_PARTS)}
        row["url"] = url
        if url in tracker:
            row["first_seen"] = tracker[url].get("first_seen") or today
            updated += 1
        else:
            row["first_seen"] = today
            added += 1
        tracker[url] = row
    if args.max_age_days:
        cutoff = (datetime.now().date() - timedelta(days=args.max_age_days)).isoformat()
        tracker = {u: r for u, r in tracker.items() if (r.get("first_seen") or today) >= cutoff}
    tmp = d / "tracker.json.tmp"
    tmp.write_text(json.dumps(tracker, ensure_ascii=False, indent=1) + "\n")
    os.replace(tmp, tracker_path)
    rows = jobs_tab(d, tracker.values())
    xlsx = d / "jobless-jobs.xlsx"
    write_xlsx(xlsx, rows, load_apps(d))
    import hashlib
    digest = hashlib.sha256(xlsx.read_bytes()).hexdigest()
    print(json.dumps({"xlsx": str(xlsx), "sha256": digest, "rows": len(rows), "added": added, "updated": updated,
                      "applications": len(load_apps(d))}))
    return 0


def read_sheets(path):
    """Every tab of an .xlsx (ours, or re-saved by Excel / Google Sheets) as {name: [[cell, ...], ...]}.
    Hyperlink formulas come back as their URL."""
    import zipfile
    import xml.etree.ElementTree as ET
    ns = {"m": NS_MAIN, "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
    rel_ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.iter("{%s}t" % NS_MAIN)))
        rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")).iter(rel_ns + "Relationship")}
        out = {}
        for sh in ET.fromstring(z.read("xl/workbook.xml")).iter("{%s}sheet" % NS_MAIN):
            target = rels.get(sh.get("{%s}id" % ns["r"]), "")
            target = target.lstrip("/") if target.startswith("/") else "xl/" + target
            if target not in names:
                continue
            sheet = ET.fromstring(z.read(target))
            links = {}  # Excel/Sheets may turn HYPERLINK formulas into relationship hyperlinks
            rel_path = target.replace("worksheets/", "worksheets/_rels/") + ".rels"
            if rel_path in names:
                srels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read(rel_path)).iter(rel_ns + "Relationship")}
                for h in sheet.iter("{%s}hyperlink" % NS_MAIN):
                    if h.get("{%s}id" % ns["r"]) in srels:
                        links[h.get("ref")] = srels[h.get("{%s}id" % ns["r"])]
            grid = []
            for r in sheet.iter("{%s}row" % NS_MAIN):
                rn = int(r.get("r")) - 1
                while len(grid) <= rn:
                    grid.append([])
                for c in r.findall("m:c", ns):
                    ref = c.get("r")
                    col = 0
                    for ch in re.match(r"[A-Z]+", ref).group(0):
                        col = col * 26 + ord(ch) - 64
                    t, v, f = c.get("t"), c.find("m:v", ns), c.find("m:f", ns)
                    if t == "inlineStr":
                        val = "".join(x.text or "" for x in c.iter("{%s}t" % NS_MAIN))
                    elif t == "s" and v is not None:
                        val = shared[int(v.text)]
                    else:
                        val = v.text if v is not None else ""
                    if f is not None and f.text and "HYPERLINK" in f.text.upper():
                        m = re.search(r'HYPERLINK\(\s*"([^"]+)"', f.text, re.I)
                        val = m.group(1) if m else val
                    val = links.get(ref, val)
                    row = grid[rn]
                    while len(row) < col:
                        row.append("")
                    row[col - 1] = val
            out[sh.get("name")] = grid
    return out


def sheet_records(grid, columns):
    """Rows of a tab as dicts keyed by our column keys, matched on header text (column order may change)."""
    if not grid:
        return []
    by_header = {h.strip().lower(): k for h, k, _ in columns}
    keys = [by_header.get((h or "").strip().lower()) for h in grid[0]]
    out = []
    for row in grid[1:]:
        rec = {k: (row[i] if i < len(row) else "") for i, k in enumerate(keys) if k}
        if any(str(v).strip() for v in rec.values()):
            out.append(rec)
    return out


def read_xlsx(path):
    """The Jobs tab (or the only tab, for older files) as tracker-style rows."""
    sheets = read_sheets(path)
    grid = sheets.get(SHEET_JOBS) or next(iter(sheets.values()), [])
    rows = sheet_records(grid, TRACKER_COLUMNS)
    for r in rows:
        try:
            r["score"] = int(float(r.get("score") or 0))
        except ValueError:
            r["score"] = 0
    return rows


def load_apps(d):
    try:
        return json.loads((d / "applications.json").read_text())
    except (OSError, ValueError):
        return []


def save_apps(d, apps):
    tmp = d / "applications.json.tmp"
    tmp.write_text(json.dumps(apps, ensure_ascii=False, indent=1) + "\n")
    os.replace(tmp, d / "applications.json")


# --- native Google Sheet --------------------------------------------------------------------------
# The skills read and write the Sheet through the Google Sheets connector: they hand this script what
# get_values returned (sync / list --values) and write what sheet-values prints with update_values.

DATE_KEYS = ("updated", "posted_at", "first_seen")


def load_values(path):
    """A tab's cells from a saved Sheets get_values result: a bare 2-D list, {"values": [...]},
    {"valueRanges": [{"values": [...]}]}, or a list of such ranges (first one wins)."""
    raw = json.loads(Path(path).read_text())
    while True:
        if isinstance(raw, dict):
            if "values" in raw:
                raw = raw["values"]
            elif raw.get("valueRanges"):
                raw = raw["valueRanges"][0]
            elif raw.get("result") is not None:
                raw = raw["result"]
            else:
                return []
        elif isinstance(raw, list) and raw and isinstance(raw[0], dict):
            raw = raw[0]
        else:
            break
    grid = []
    for row in raw or []:
        out = []
        for v in row if isinstance(row, list) else [row]:
            if isinstance(v, str):
                m = re.match(r'\s*=\s*HYPERLINK\(\s*"([^"]+)"', v, re.I)
                v = m.group(1) if m else v
            out.append(v)
        grid.append(out)
    return grid


def clean_dates(recs):
    """Sheets may turn typed dates into serial numbers or its own format: back to YYYY-MM-DD."""
    for r in recs:
        for k in DATE_KEYS:
            v = r.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and 20000 < v < 80000:
                r[k] = (datetime(1899, 12, 30) + timedelta(days=int(v))).date().isoformat()
            elif isinstance(v, str):
                for fmt in ("%m/%d/%Y", "%d/%m/%Y", "%Y/%m/%d"):
                    try:
                        r[k] = datetime.strptime(v.strip(), fmt).date().isoformat()
                        break
                    except ValueError:
                        pass
    return recs


def clean_scores(recs):
    for r in recs:
        try:
            r["score"] = int(float(r["score"])) if str(r.get("score") or "").strip() else ""
        except ValueError:
            r["score"] = ""
    return recs


def sheet_state(d, **update):
    """Rows last written to / read from each tab, so a rewrite can blank rows that are no longer used."""
    path = d / "sheet_state.json"
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError):
        state = {}
    if update:
        state.update(update)
        path.write_text(json.dumps(state) + "\n")
    return state


def tab_values(columns, recs):
    rows = [[h for h, _, _ in columns]]
    for r in recs:
        row = []
        for _, k, _ in columns:
            v = r.get(k)
            if k in DATE_KEYS and v:
                v = str(v)[:10]
            row.append("" if v is None else v)
        rows.append(row)
    return rows


def cmd_sheet_values(args):
    """The Jobs and/or Applications tab as cell values for the Sheets connector's update_values, padded with
    blank rows over whatever the last write left below."""
    d = need_data_dir()
    state = sheet_state(d)
    out, update = {}, {}
    tabs = ["jobs", "applications"] if args.tab == "both" else [args.tab]
    if "jobs" in tabs:
        try:
            tracker = json.loads((d / "tracker.json").read_text())
        except (OSError, ValueError):
            tracker = {}
        vals = tab_values(TRACKER_COLUMNS, jobs_tab(d, tracker.values()))
        update["jobs_rows"] = len(vals)
        vals += [[""] * len(TRACKER_COLUMNS)] * max(0, state.get("jobs_rows", 0) - len(vals))
        out["jobs"] = {"range": f"{SHEET_JOBS}!A1:{col_name(len(TRACKER_COLUMNS) - 1)}{len(vals)}",
                       "rows": update["jobs_rows"] - 1, "values": vals}
    if "applications" in tabs:
        apps = [dict(a, n=i) for i, a in enumerate(load_apps(d), 1)]
        vals = tab_values(APP_COLUMNS, apps)
        update["apps_rows"] = len(vals)
        vals += [[""] * len(APP_COLUMNS)] * max(0, state.get("apps_rows", 0) - len(vals))
        out["applications"] = {"range": f"{SHEET_APPS}!A1:{col_name(len(APP_COLUMNS) - 1)}{len(vals)}",
                               "rows": update["apps_rows"] - 1, "values": vals}
    sheet_state(d, **update)
    text = json.dumps(out, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text + "\n")
        print(json.dumps({k: {"range": v["range"], "rows": v["rows"]} for k, v in out.items()} | {"file": args.out}))
    else:
        print(text)
    return 0


def cmd_sync(args):
    """Pull the Applications tab (a saved get_values result of the Google Sheet, or a downloaded .xlsx)
    into applications.json."""
    d = need_data_dir()
    if args.values:
        grid = load_values(args.values)
        if not grid or "status" not in [str(h).strip().lower() for h in grid[0]]:
            print(json.dumps({"error": "not_applications_tab",
                              "hint": "expected the Applications tab with its header row (range Applications!A1:K)"}))
            return 2
        sheets = {SHEET_APPS: grid}
        sheet_state(d, apps_rows=max(len(grid), sheet_state(d).get("apps_rows", 0)))
    else:
        sheets = read_sheets(args.xlsx)
    if SHEET_APPS not in sheets:
        print(json.dumps({"applications": len(load_apps(d)), "pulled": False,
                          "reason": "no Applications tab in that file; keeping the local list"}))
        return 0
    header = [str(h).strip().lower() for h in (sheets[SHEET_APPS] or [[]])[0]]
    apps = [{k: v for k, v in a.items() if k != "n"} for a in clean_scores(clean_dates(sheet_records(sheets[SHEET_APPS], APP_COLUMNS)))]
    local = load_apps(d)
    for a in apps:  # a link cell that reads back as "Open" (old HYPERLINK formula): keep the URL we had
        if not re.match(r"https?://", str(a.get("url") or "")):
            same = [x for x in local if (x.get("role"), x.get("company")) == (a.get("role"), a.get("company"))]
            a["url"] = same[0].get("url", "") if len(same) == 1 else a.get("url", "")
    if local and not apps:
        # An emptied tab would wipe the local list: keep a backup in case that was not intended.
        (d / "applications.backup.json").write_text(json.dumps(local, ensure_ascii=False, indent=1) + "\n")
    for a in apps:  # a tab without the Score column yet (older layout): keep scores we already had
        if a.get("score") in (None, ""):
            same = [x for x in local if canonical_url(x.get("url") or "") == canonical_url(a.get("url") or "")]
            a["score"] = same[0].get("score", "") if same else ""
    save_apps(d, apps)
    out = {"applications": len(apps), "pulled": True}
    if "score" not in header:
        out["needs_score_column"] = True  # see docs/sheet-sync.md: insert column B before writing
    print(json.dumps(out))
    return 0


def jobs_order(rows):
    """Order of the Jobs tab (and its # column): score high to low, then first added."""
    return sorted(rows, key=lambda r: (-(r.get("score") or 0), r.get("first_seen") or "", r.get("url") or ""))


def jobs_tab(d, rows):
    """Rows as they appear on the Jobs tab: roles already in Applications left out, sorted, numbered from 1."""
    applied = {canonical_url(a.get("url") or "") for a in load_apps(d) if a.get("url")}
    out = [dict(r) for r in jobs_order(rows) if canonical_url(r.get("url") or "") not in applied]
    for i, r in enumerate(out, 1):
        r["n"] = i
    return out


def app_row(j, status, today):
    mode, loc = j.get("work_mode") or "", j.get("location") or ""
    return {"score": j.get("score") if j.get("score") not in (None, "") else "",
            "role": j.get("title"), "company": j.get("company") or "", "recruiter": "",
            "requirements": j.get("stack") or "",
            "type": f"{mode} ({loc})" if mode and loc and mode.lower() not in loc.lower() else (loc or mode),
            "salary": j.get("salary") or "", "status": status, "url": canonical_url(j.get("url") or ""),
            "notes": "", "updated": today}


def resolve_jobs(rows, target):
    """A Jobs-tab target -> matching rows. '#3' / '3' = the # column, a URL, or part of a role/company name."""
    t = target.strip()
    if re.fullmatch(r"#?\d+", t):
        i = int(t.lstrip("#"))
        return rows[i - 1:i] if 1 <= i <= len(rows) else []
    if re.match(r"https?://", t):
        url = canonical_url(t)
        return [r for r in rows if canonical_url(r.get("url") or "") == url]
    words = t.lower().split()
    hay = lambda r: f"{r.get('title') or ''} {r.get('company') or ''}".lower()
    exact = [r for r in rows if (r.get("title") or "").lower() == t.lower()]
    return exact or [r for r in rows if all(w in hay(r) for w in words)]


def cmd_apply(args):
    """Copy (or with --move, move) Jobs-tab roles into the Applications tab."""
    d = need_data_dir()
    try:
        tracker = json.loads((d / "tracker.json").read_text())
    except (OSError, ValueError):
        tracker = {}
    tab = jobs_tab(d, tracker.values())
    # Resolve every target before changing anything, so '#3 #5' means the numbers the user saw.
    picks, problems, external = [], [], []
    for target in args.target:
        found = resolve_jobs(tab, target)
        if len(found) == 1:
            picks.append(found[0])
        elif not found and re.match(r"https?://", target.strip()):
            # A link that isn't on the Jobs tab: added from details the skill read off the posting.
            external.append(canonical_url(target))
        else:
            problems.append({"target": target, "matches": [
                {"#": r["n"], "score": r.get("score"), "title": r.get("title"),
                 "company": r.get("company"), "url": r.get("url")} for r in found[:10]],
                "count": len(found)})
    if problems:
        # Nothing is changed when any target is missing or ambiguous: the skill asks the user which one.
        print(json.dumps({"error": "not_found_or_ambiguous", "targets": problems}, ensure_ascii=False, indent=1))
        return 3
    if external:
        if not args.role or len(external) > 1:
            print(json.dumps({"error": "needs_details", "urls": external,
                              "hint": "not on the Jobs tab: rerun one link at a time with --role and --company "
                                      "(plus --requirements, --type, --salary, --notes when known)"},
                             ensure_ascii=False, indent=1))
            return 5
        picks.append({"score": args.score, "title": args.role, "company": args.company or "", "stack": args.requirements or "",
                      "work_mode": "", "location": args.type or "", "salary": args.salary or "",
                      "url": external[0], "n": None, "portal": "manual", "_notes": args.notes or ""})
    apps = load_apps(d)
    have = {canonical_url(a.get("url") or "") for a in apps if a.get("url")}
    today = datetime.now().date().isoformat()
    done, skipped = [], []
    for j in picks:
        url = canonical_url(j["url"])
        if url in have:
            skipped.append(j.get("title"))
        else:
            apps.append(dict(app_row(j, args.status, today), notes=j.get("_notes", "")))
            have.add(url)
            done.append({"#": j["n"], "title": j.get("title"), "company": j.get("company")})
        if args.move:
            tracker.pop(j["url"], None)
    save_apps(d, apps)
    if args.move:
        tmp = d / "tracker.json.tmp"
        tmp.write_text(json.dumps(tracker, ensure_ascii=False, indent=1) + "\n")
        os.replace(tmp, d / "tracker.json")
        # Mark as seen too, so later searches don't offer the role again.
        seen = load_seen(d)
        for j in picks:
            seen.setdefault(canonical_url(j["url"]), {"title": j.get("title"), "company": j.get("company"),
                                                      "portal": j.get("portal"), "fit": "applied",
                                                      "posted_at": j.get("posted_at"), "first_seen": today})
        tmp = d / "seen_jobs.json.tmp"
        tmp.write_text(json.dumps(seen, ensure_ascii=False, indent=1) + "\n")
        os.replace(tmp, d / "seen_jobs.json")
    print(json.dumps({"moved" if args.move else "added": done, "already_in_applications": skipped,
                      "status": args.status, "applications": len(apps)}, ensure_ascii=False))
    return 0


UPDATE_FIELDS = ["score", "role", "company", "recruiter", "requirements", "type", "salary", "status", "url", "notes"]


def resolve_apps(apps, target):
    """Applications-tab target -> matching row indexes. '#2' / '2' = row number on the tab, else a link or name."""
    t = target.strip()
    if re.fullmatch(r"#?\d+", t):
        i = int(t.lstrip("#"))
        return [i - 1] if 1 <= i <= len(apps) else []
    if re.match(r"https?://", t):
        url = canonical_url(t)
        return [i for i, a in enumerate(apps) if canonical_url(a.get("url") or "") == url]
    words = t.lower().split()
    exact = [i for i, a in enumerate(apps) if (a.get("role") or "").lower() == t.lower()]
    return exact or [i for i, a in enumerate(apps)
                     if all(w in f"{a.get('role') or ''} {a.get('company') or ''}".lower() for w in words)]


def cmd_update(args):
    """Change fields of one Applications row and stamp its Updated date."""
    d = need_data_dir()
    apps = load_apps(d)
    found = resolve_apps(apps, args.target)
    if len(found) != 1:
        print(json.dumps({"error": "not_found_or_ambiguous", "target": args.target, "count": len(found),
                          "matches": [{"#": i + 1, "role": apps[i].get("role"), "company": apps[i].get("company"),
                                       "status": apps[i].get("status")} for i in found[:10]]},
                         ensure_ascii=False, indent=1))
        return 3
    changes = {k: getattr(args, k) for k in UPDATE_FIELDS if getattr(args, k) is not None}
    if "score" in changes:
        changes["score"] = max(0, min(100, changes["score"]))
    if args.status is not None:
        match = [st for st, _ in APP_STATUSES if st.lower() == args.status.strip().lower()]
        if not match:
            print(json.dumps({"error": "unknown_status", "status": args.status,
                              "allowed": [st for st, _ in APP_STATUSES]}, indent=1))
            return 4
        changes["status"] = match[0]
    row = apps[found[0]]
    before = {k: row.get(k, "") for k in changes}
    if args.add_note:
        stamp = datetime.now().date().isoformat()
        old = (changes.get("notes", row.get("notes")) or "").strip()
        changes["notes"] = f"{old}\n{stamp}: {args.add_note}".strip() if old else f"{stamp}: {args.add_note}"
        before.setdefault("notes", row.get("notes", ""))
    if not changes:
        print(json.dumps({"error": "nothing_to_change"}))
        return 2
    row.update(changes)
    row["updated"] = datetime.now().date().isoformat()
    save_apps(d, apps)
    print(json.dumps({"#": found[0] + 1, "role": row.get("role"), "company": row.get("company"),
                      "before": before, "after": changes}, ensure_ascii=False, indent=1))
    return 0


def cmd_list(args):
    d = need_data_dir()
    if args.applications:
        if args.values:
            apps = clean_scores(clean_dates(sheet_records(load_values(args.values), APP_COLUMNS)))
        elif args.xlsx:
            apps = sheet_records(read_sheets(args.xlsx).get(SHEET_APPS, []), APP_COLUMNS)
        else:
            apps = load_apps(d)
        order = {s: i for i, (s, _) in enumerate(APP_STATUSES)}
        apps = [dict(a, n=i) for i, a in enumerate(apps, 1)]  # '#' = row on the tab, kept after filter/sort
        if args.query:
            apps = [a for a in apps if args.query.lower() in " ".join(str(v) for v in a.values()).lower()]
        apps.sort(key=lambda a: (order.get(a.get("status"), -1), a.get("updated") or ""))
        cell = lambda v: str(v or "").replace("|", "/").replace("\n", " ").strip() or "-"
        print("| # | Status | Score | Role | Company | Recruiter/HR | Type | Salary | Updated | Link |")
        print("|---|---|---|---|---|---|---|---|---|---|")
        for i, a in enumerate(apps, 1):
            print(f"| {a['n']} | {cell(a.get('status'))} | {cell(a.get('score'))} | {cell(a.get('role'))} | {cell(a.get('company'))} | "
                  f"{cell(a.get('recruiter'))} | {cell(a.get('type'))} | {cell(a.get('salary'))} | "
                  f"{cell(a.get('updated'))} | {'[open](' + a['url'] + ')' if a.get('url') else '-'} |")
        print(f"{len(apps)} applications", file=sys.stderr)
        return 0
    if args.values:
        rows = clean_dates(sheet_records(load_values(args.values), TRACKER_COLUMNS))
        for r in rows:
            try:
                r["score"] = int(float(r.get("score") or 0))
            except ValueError:
                r["score"] = 0
    elif args.xlsx:
        rows = read_xlsx(args.xlsx)
    else:
        try:
            rows = jobs_tab(d, json.loads((d / "tracker.json").read_text()).values())
        except (OSError, ValueError):
            print("no tracker.json yet: run search-jobs first, or pass --xlsx with a downloaded copy", file=sys.stderr)
            return 2
    total = len(rows)
    if args.min_score:
        rows = [r for r in rows if (r.get("score") or 0) >= args.min_score]
    if args.mode:
        want = args.mode.lower().replace("-", "").replace(" ", "")
        rows = [r for r in rows if (r.get("work_mode") or "").lower().replace("-", "") == want]
    if args.since:
        rows = [r for r in rows if (r.get("first_seen") or "") >= args.since]
    if args.query:
        q = args.query.lower()
        rows = [r for r in rows if q in " ".join(str(r.get(k) or "") for k in
                                                 ("title", "company", "stack", "location", "note")).lower()]
    rows = jobs_order(rows)
    shown = rows[:args.limit] if args.limit else rows
    if args.format == "json":
        print(json.dumps(shown, ensure_ascii=False, indent=1))
    else:
        cell = lambda v: str(v or "").replace("|", "/").replace("\n", " ").strip() or "-"
        print("| # | Score | Role | Company | Stack | Mode | Location | Salary | Link |")
        print("|---|---|---|---|---|---|---|---|---|")
        for i, r in enumerate(shown, 1):
            print(f"| {r.get('n') or i} | {r.get('score')} | {cell(r.get('title'))} | {cell(r.get('company'))} | "
                  f"{cell(r.get('stack'))} | {cell(r.get('work_mode'))} | {cell(r.get('location'))} | "
                  f"{cell(r.get('salary'))} | [open]({canonical_url(r.get('url') or '')}) |")
    print(f"showing {len(shown)} of {len(rows)} matching ({total} in tracker)", file=sys.stderr)
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("where")
    p = sub.add_parser("init"); p.add_argument("--dir", required=True)
    p = sub.add_parser("fetch"); p.add_argument("--hours")
    p = sub.add_parser("threads"); p.add_argument("--hours")
    p = sub.add_parser("new"); p.add_argument("--results", required=True)
    p = sub.add_parser("store"); p.add_argument("--results", required=True)
    p = sub.add_parser("list"); p.add_argument("--min-score", type=int); p.add_argument("--mode")
    p.add_argument("--since"); p.add_argument("--query"); p.add_argument("--limit", type=int)
    p.add_argument("--xlsx"); p.add_argument("--format", choices=["md", "json"], default="md")
    p.add_argument("--applications", action="store_true")
    p.add_argument("--values", help="a saved Sheets get_values result of the tab to list")
    p = sub.add_parser("sync"); g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--values", help="a saved Sheets get_values result of the Applications tab")
    g.add_argument("--xlsx", help="a downloaded .xlsx copy")
    p = sub.add_parser("sheet-values"); p.add_argument("--tab", choices=["jobs", "applications", "both"], default="both")
    p.add_argument("--out", help="write the values JSON here and print only a summary")
    p = sub.add_parser("update"); p.add_argument("target")
    for k in UPDATE_FIELDS:
        p.add_argument("--" + k, type=int if k == "score" else str)
    p.add_argument("--add-note", help="append a dated line to Notes")
    p = sub.add_parser("apply"); p.add_argument("target", nargs="+"); p.add_argument("--status", default="To apply")
    p.add_argument("--move", action="store_true", help="also remove the roles from the Jobs tab")
    for k in ("role", "company", "requirements", "type", "salary", "notes"):  # for a link not on the Jobs tab
        p.add_argument("--" + k)
    p.add_argument("--score", type=int, help="0-100 match score for a link not on the Jobs tab")
    p = sub.add_parser("track"); p.add_argument("--results"); p.add_argument("--max-age-days", type=int, default=60)
    args = ap.parse_args()
    return {"where": cmd_where, "init": cmd_init, "fetch": cmd_fetch, "threads": cmd_threads, "new": cmd_new, "store": cmd_store, "track": cmd_track, "list": cmd_list, "sync": cmd_sync, "apply": cmd_apply, "update": cmd_update, "sheet-values": cmd_sheet_values}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
