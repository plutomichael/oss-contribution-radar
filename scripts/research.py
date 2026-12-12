#!/usr/bin/env python3
"""Research large OSS repos (>=10k stars) and compute newcomer PR metrics.

Reads PAT_GITHUB from env (never printed). Writes data/projects.json.
Method (documented per-record):
- Sample: up to 50 merged PRs in last 180 days via Search API, sorted by updated desc.
- First-time contributor: author's earliest created PR in repo (REST pulls?author=)
  equals this PR's created_at (within 1s).
- First response: earliest issue comment or PR review by a non-author.
- Medians suppressed when first-time merged sample < 5.
Rate limits: paces search calls; core budget is separate.
"""
import os, json, re, sys, time, statistics, urllib.request, urllib.error, urllib.parse
from datetime import datetime, timedelta, timezone

API = "https://api.github.com"
TOKEN = os.environ.get("PAT_GITHUB", "")
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "oss-contribution-radar",
           **({"Authorization": f"Bearer {TOKEN}"} if TOKEN else {})}
NOW = datetime.now(timezone.utc)
SINCE = (NOW - timedelta(days=180)).strftime("%Y-%m-%d")

REPOS = [
    ("fastapi/fastapi", 1, "Excellent docs, many beginner issues, async Python APIs."),
    ("django/django", 2, "Batteries-included framework; formal ticket workflow, very welcoming docs."),
    ("pallets/flask", 1, "Small core team, focused microframework, beginner-friendly issues."),
    ("vitejs/vite", 2, "Next-gen frontend tooling; active maintainer reviews."),
    ("vuejs/core", 2, "Vue 3 core framework; progressive docs and test coverage work."),
    ("tailwindlabs/tailwindcss", 2, "Utility-first CSS; docs and playground contributions common."),
    ("vercel/next.js", 3, "React framework at huge scale; steep codebase but many labelled issues."),
    ("prettier/prettier", 2, "Code formatter; language-plugin and docs contributions welcome."),
]

def req(path, params=None):
    url = API + path
    if params: url += "?" + urllib.parse.urlencode(params)
    r = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            time.sleep(20); return req(path, params)
        raise

def search_count(q):
    time.sleep(2.2)  # search API: 30/min
    d = req("/search/issues", {"q": q, "per_page": 1})
    return d.get("total_count", 0)

def gql(query):
    body = json.dumps({"query": query}).encode()
    r = urllib.request.Request(API + "/graphql", data=body, headers={**HEADERS, "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=60) as resp:
        return json.load(resp).get("data") or {}

GFI_LABELS = ["good first issue", "good-first-issue", "beginner", "beginner-friendly", "easy", "easy pickings", "low-hanging-fruit", "first-timers-only", "starter"]
HW_LABELS = ["help wanted", "help-wanted", "up-for-grabs"]

def label_or_count(full, labels):
    # GitHub search OR of label: qualifiers is unreliable (422 / zero results);
    # sum per-label total_count instead. An issue with two counted labels may double-count (rare).
    return sum(search_count(f'repo:{full} is:issue is:open label:"{l}"') for l in labels)

def parse_dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None

def median_or_none(vals):
    return round(statistics.median(vals), 1) if len(vals) >= 1 else None

def contributing(repo):
    # community/profile + direct paths fallback
    guide_url, text = None, ""
    try:
        prof = req(f"/repos/{repo}/community/profile")
        f = (prof.get("files") or {}).get("contributing") or {}
        guide_url = f.get("url")
    except Exception:
        pass
    for cand in ["CONTRIBUTING.md", ".github/CONTRIBUTING.md", "docs/contributing.md"]:
        try:
            d = req(f"/repos/{repo}/contents/{cand}")
            break
        except Exception:
            d = None
        if d and d.get("download_url"):
            guide_url = d.get("html_url")
            try:
                txt = urllib.request.urlopen(urllib.request.Request(d["download_url"], headers={"User-Agent":"radar"}), timeout=30).read().decode("utf-8", "ignore")
                if txt: text = txt
            except Exception: pass
            break
    if not text and guide_url:
        # try raw via contents API media (best effort)
        try:
            d = req(f"/repos/{repo}/contents/CONTRIBUTING.md")
            if d.get("content"):
                import base64; text = base64.b64decode(d["content"]).decode("utf-8","ignore")
        except Exception: pass
    steps = []
    for line in text.splitlines():
        m = re.match(r"\s*(?:[-*+]|\d+[.)])\s+(.+)", line)
        if m:
            s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", m.group(1)).strip(" `*")
            s = re.sub(r"<[^>]+>", "", s)
            if 25 <= len(s) <= 180 and any(k in s.lower() for k in ["fork","clone","install","test","branch","commit","pull request","run","make","npm","pip","poetry","docs"]):
                steps.append(s)
        if len(steps) >= 6: break
    low = text.lower()
    requires_cla = ("contributor license agreement" in low or re.search(r"\bcla\b", low) is not None or "developer certificate of origin" in low or re.search(r"\bdco\b", low) is not None) if text else None
    return guide_url, text[:4000], steps, requires_cla

def research(full, difficulty, reason):
    print(f"== {full}", flush=True)
    repo = req(f"/repos/{full}")
    stars = repo.get("stargazers_count", 0)
    if stars < 10000:
        print(f"  SKIP stars={stars}"); return None
    gfi = label_or_count(full, GFI_LABELS)
    hw  = label_or_count(full, HW_LABELS)
    doc = search_count(f'repo:{full} is:issue is:open label:"documentation"')
    guide_url, guide_text, steps, requires_cla = contributing(full)
    if not steps:
        steps = ["Fork the repository, create a topic branch, and make a focused change.",
                 "Run the project's test suite locally before opening a pull request.",
                 "Open a PR describing the problem, your change, and how you tested it."]
    # merged PR sample via GraphQL (newest 100 by creation, merged within 365d);
    # first-timer = no earlier PR by same author in repo (aliased GraphQL search, 1 call per 20 PRs)
    owner, rname = full.split("/")
    nodes = []
    try:
        data = gql(f'query{{repository(owner:"{owner}",name:"{rname}"){{pullRequests(states:MERGED,first:100,orderBy:{{field:CREATED_AT,direction:DESC}}){{nodes{{number,title,createdAt,mergedAt,author{{login}},authorAssociation}}}}}}}}')
        cutoff = NOW - timedelta(days=365)
        for n in ((data.get("repository") or {}).get("pullRequests") or {}).get("nodes") or []:
            m = parse_dt(n.get("mergedAt"))
            if m and m >= cutoff and (n.get("author") or {}).get("login"):
                nodes.append(n)
    except Exception as e:
        print(f"  GraphQL sample failed: {e}", flush=True)
    nodes = nodes[:60]
    items = nodes  # sample_size = checked merged PRs
    prior_counts = {}
    for start in range(0, len(nodes), 20):
        chunk = nodes[start:start+20]
        parts = []
        for i, n in enumerate(chunk):
            parts.append(f'a{i}: search(query:"repo:{full} is:pr author:{n["author"]["login"]} created:<{n["createdAt"]}", type:ISSUE, first:1){{issueCount}}')
        try:
            res = gql("query{" + " ".join(parts) + "}")
            for i, n in enumerate(chunk):
                prior_counts[n["number"]] = (res.get(f"a{i}") or {}).get("issueCount")
        except Exception as e:
            print(f"  prior-PR check chunk failed: {e}", flush=True)
    first_resp_hours, merge_hours, examples = [], [], []
    first_time_count = 0
    for it in items:
        num = it["number"]; author = it["author"]["login"]
        created = parse_dt(it.get("createdAt")); merged = parse_dt(it.get("mergedAt"))
        if prior_counts.get(num) != 0: continue
        first_time_count += 1
        # first non-author response
        first_resp = None
        try:
            comments = req(f"/repos/{full}/issues/{num}/comments", {"per_page":100})
            for c in comments:
                if (c.get("user") or {}).get("login") != author:
                    first_resp = parse_dt(c.get("created_at")); break
        except Exception: pass
        try:
            reviews = req(f"/repos/{full}/pulls/{num}/reviews", {"per_page":100})
            cand = [parse_dt(r.get("submitted_at")) for r in reviews if (r.get("user") or {}).get("login") != author]
            cand = [c for c in cand if c]
            if cand and (first_resp is None or min(cand) < first_resp): first_resp = min(cand)
        except Exception: pass
        rh = round((first_resp-created).total_seconds()/3600,1) if first_resp else None
        mh = round((merged-created).total_seconds()/3600,1) if merged and created else None
        if rh is not None: first_resp_hours.append(rh)
        if mh is not None: merge_hours.append(mh)
        if len(examples) < 10:
            examples.append({"number":num,"title":it.get("title",""),"url":f"https://github.com/{full}/pull/{num}",
                "author_login":author,"merged_at":it.get("mergedAt"),
                "time_to_first_response_hours":rh,"time_to_merge_hours":mh})
    sparse = first_time_count < 5
    stats = {
        "sample_size": len(items), "sample_window_days": 365,
        "first_time_merged_count": first_time_count,
        "median_hours_first_response": None if sparse else median_or_none(first_resp_hours),
        "median_days_to_merge": None if sparse else (round(statistics.median(merge_hours)/24,1) if merge_hours else None),
        "computed_at": NOW.isoformat(),
        "method": "Newest 60 merged PRs (merged within 365d) via GraphQL; first-timer = aliased search finds no earlier PR by same author in repo before this PR's creation; first response = earliest non-author comment/review. Medians null if <5 first-timers.",
        "examples": examples,
    }
    base = f"https://github.com/{full}/issues?q=is%3Aissue+is%3Aopen+"
    ways = []
    if gfi: ways.append({"type":"code","title":"Fix a newcomer-labelled issue","description":"Open issues with beginner labels (good first issue / beginner-friendly / easy / easy pickings / first-timers-only…) — count is the sum across those labels; the link opens the canonical 'good first issue' label search.","labels":["good first issue"],"open_count":gfi,"search_url":base+"label%3A%22good+first+issue%22","difficulty":1})
    if hw: ways.append({"type":"code","title":"Pick up a 'help wanted' issue","description":"Broader maintainer-flagged help-wanted work (count summed across help wanted / help-wanted / up-for-grabs labels).","labels":["help wanted"],"open_count":hw,"search_url":base+"label%3A%22help+wanted%22","difficulty":difficulty})
    if doc: ways.append({"type":"docs","title":"Improve documentation","description":"Open documentation issues — often the fastest first merged PR.","labels":["documentation"],"open_count":doc,"search_url":base+"label%3Adocumentation","difficulty":1})
    ways.append({"type":"triage","title":"Triage and reproduce issues","description":"Confirm bug reports, add minimal reproductions, and improve issue titles — valued before code.","labels":[],"open_count":None,"search_url":repo["html_url"]+"/issues","difficulty":1})
    lic = ((repo.get("license") or {}).get("spdx_id"))
    return {
        "id": full.lower().replace("/", "--"), "name": repo.get("name"), "full_name": full,
        "owner": repo.get("owner",{}).get("login"), "repo_url": repo.get("html_url"),
        "description": repo.get("description"), "primary_language": repo.get("language"),
        "languages": [], "topics": repo.get("topics") or [], "license": lic,
        "stars": stars, "forks": repo.get("forks_count",0), "open_issues": repo.get("open_issues_count",0),
        "last_push_at": repo.get("pushed_at"), "archived": bool(repo.get("archived")),
        "homepage_url": repo.get("homepage") or None,
        "good_first_issue_count": gfi, "help_wanted_count": hw,
        "labels": GFI_LABELS + HW_LABELS + ["documentation"],
        "difficulty": difficulty, "difficulty_reason": reason,
        "data_quality": "sparse" if sparse else ("partial" if not guide_url else "full"),
        "contributing": {"guide_url": guide_url, "steps": steps,
                         "prerequisites": ["GitHub account"], "gotchas": [],
                         "summary": (guide_text[:600].replace("\n"," ") if guide_text else None)},
        "requires_cla": requires_cla,
        "newcomer_stats": stats,
        "ways_to_contribute": ways,
        "source": {"github_updated_at": repo.get("updated_at"), "analyzed_at": NOW.isoformat(), "analyzer_version":"hermes-radar-1"},
        "last_researched_at": NOW.date().isoformat(),
    }

def main():
    out_path = os.path.join(os.path.dirname(__file__), "..", "data", "projects.json")
    projects = []
    for full, diff, reason in REPOS:
        try:
            p = research(full, diff, reason)
            if p: projects.append(p)
        except Exception as e:
            print(f"ERROR {full}: {e}", file=sys.stderr, flush=True)
    envelope = {"schema_version":1, "generated_at": NOW.isoformat(), "projects": projects}
    with open(out_path,"w") as f: json.dump(envelope,f,indent=2)
    print(f"Wrote {len(projects)} projects -> {out_path}")

if __name__ == "__main__": main()
