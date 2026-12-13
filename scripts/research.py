#!/usr/bin/env python3
"""Research large OSS repos (>=10k stars) at scale and compute newcomer PR metrics.

Reads PAT_GITHUB from env (never printed). Writes data/projects.json
(env RADAR_OUTPUT overrides path; env TARGET_PROJECTS overrides count, default 200).

Pipeline (all GraphQL aliased batches — one HTTP call per chunk, cost ~1pt each):
 1. Seeds: curated 8 + GoodFirstIssue.dev repositories.toml
    (DeepSourceCorp/good-first-issue data/repositories.toml) + GitHub repo
    search (topic:good-first-issue, stars:>=10000).
 2. Metadata batch (25 repos/call): stars/forks/language/topics/license/pushed.
    Filter: stars >= 10000, not archived. Curated first, rest by stars desc.
 3. Label counts: aliased search per label (9 beginner + 3 help-wanted + docs).
 4. Contributing guide: raw.githubusercontent fetch of candidate paths
    (threaded), steps/CLA extracted from the actual guide text.
 5. Newcomer stats: newest 30 merged PRs merged within 365d (GraphQL, incl.
    comments/reviews inline); first-timer = aliased search finds no earlier
    PR by same author in repo (chunked 50 aliases/call); first response =
    earliest non-author comment/review. Medians null when first-timers < 5.
"""
import os, json, re, sys, time, statistics, urllib.request, urllib.error, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

API = "https://api.github.com"
TOKEN = os.environ.get("PAT_GITHUB", "")
HEADERS = {"Accept": "application/vnd.github+json", "User-Agent": "oss-contribution-radar",
           **({"Authorization": f"Bearer {TOKEN}"} if TOKEN else {})}
NOW = datetime.now(timezone.utc)
TARGET = int(os.environ.get("TARGET_PROJECTS", "200"))
OUT = os.environ.get("RADAR_OUTPUT") or os.path.join(os.path.dirname(__file__), "..", "data", "projects.json")
CUTOFF = NOW - timedelta(days=365)

CURATED = [
    ("fastapi/fastapi", 1, "Excellent docs, many beginner issues, async Python APIs."),
    ("django/django", 2, "Batteries-included framework; formal ticket workflow, very welcoming docs."),
    ("pallets/flask", 1, "Small core team, focused microframework, beginner-friendly issues."),
    ("vitejs/vite", 2, "Next-gen frontend tooling; active maintainer reviews."),
    ("vuejs/core", 2, "Vue 3 core framework; progressive docs and test coverage work."),
    ("tailwindlabs/tailwindcss", 2, "Utility-first CSS; docs and playground contributions common."),
    ("vercel/next.js", 3, "React framework at huge scale; steep codebase but many labelled issues."),
    ("prettier/prettier", 2, "Code formatter; language-plugin and docs contributions welcome."),
]
CURATED_MAP = {f.lower(): (d, r) for f, d, r in CURATED}
GFI_LABELS = ["good first issue", "good-first-issue", "beginner", "beginner-friendly", "easy",
              "easy pickings", "low-hanging-fruit", "first-timers-only", "starter"]
HW_LABELS = ["help wanted", "help-wanted", "up-for-grabs"]
ALL_LABELS = GFI_LABELS + HW_LABELS + ["documentation"]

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

def gql(query):
    body = json.dumps({"query": query}).encode()
    last_exc = None
    for attempt in range(5):
        r = urllib.request.Request(API + "/graphql", data=body, headers={**HEADERS, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(r, timeout=120) as resp:
                payload = json.load(resp)
            if payload.get("errors") and not payload.get("data"):
                raise RuntimeError(str(payload["errors"])[:300])
            if payload.get("errors"):
                print(f"graphql partial errors: {str(payload['errors'])[:200]}", flush=True)
            return payload.get("data") or {}
        except urllib.error.HTTPError as e:
            last_exc = e
            if e.code in (403, 429, 500, 502, 503, 504) and attempt < 4:
                time.sleep(15 * (attempt + 1)); continue
            raise
        except Exception as e:  # URLError, timeouts, resets
            last_exc = e
            if attempt < 4:
                time.sleep(15 * (attempt + 1)); continue
            raise
    raise last_exc

def parse_dt(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None

def median_or_none(vals):
    return round(statistics.median(vals), 1) if vals else None

# ---------------- seeds ----------------
def seed_names():
    seen, out = set(), []
    def add(full):
        full = full.strip().strip("'\"").removeprefix("github.com/")
        if "/" not in full: return
        k = full.lower()
        if k not in seen:
            seen.add(k); out.append(full)
    for f, _, _ in CURATED: add(f)
    try:
        url = "https://raw.githubusercontent.com/DeepSourceCorp/good-first-issue/HEAD/data/repositories.toml"
        txt = urllib.request.urlopen(url, timeout=30).read().decode("utf-8", "ignore")
        for m in re.findall(r"'github\.com/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)'", txt):
            add(m)
        print(f"seeds: GFI toml total so far {len(out)}", flush=True)
    except Exception as e:
        print(f"seed toml failed: {e}", flush=True)
    for q in ("topic:good-first-issue stars:>=10000", "stars:>=10000 good-first-issue in:name,description"):
        for page in (1, 2, 3):
            try:
                time.sleep(2.2)
                d = req("/search/repositories", {"q": q, "sort": "stars", "order": "desc", "per_page": 100, "page": page})
                items = d.get("items") or []
                for it in items: add(it["full_name"])
                if len(items) < 100: break
            except Exception as e:
                print(f"seed search failed ({q} p{page}): {e}", flush=True); break
        print(f"seeds: after search total {len(out)}", flush=True)
    return out

# ---------------- batched GraphQL ----------------
def meta_batch(fulls):
    out = {}
    for s in range(0, len(fulls), 25):
        chunk = fulls[s:s+25]
        parts = []
        for i, full in enumerate(chunk):
            owner, name = full.split("/", 1)
            parts.append(
                f'r{i}: repository(owner:"{owner}",name:"{name}"){{'
                'nameWithOwner name description stargazerCount forkCount isArchived pushedAt updatedAt url homepageUrl '
                'primaryLanguage{name} languages(first:10){nodes{name}} licenseInfo{spdxId} '
                'repositoryTopics(first:20){nodes{topic{name}}} issues(states:OPEN,first:0){totalCount} '
                'defaultBranchRef{name} }')
        data = gql("query{ " + " ".join(parts) + " rateLimit{remaining} }")
        for i, full in enumerate(chunk):
            m = data.get(f"r{i}")
            if m: out[full.lower()] = m
        print(f"meta: {min(s+25,len(fulls))}/{len(fulls)} (rate remaining {((data.get('rateLimit') or {}).get('remaining'))})", flush=True)
    return out

def aliased_search_counts(pairs):
    out = []
    for s in range(0, len(pairs), 50):
        chunk = pairs[s:s+50]
        parts = [f'a{i}: search(query:"{q}", type:ISSUE, first:1){{issueCount}}' for i, q in enumerate(chunk)]
        try:
            data = gql("query{ " + " ".join(parts) + " }")
            out.extend([(data.get(f"a{i}") or {}).get("issueCount") for i in range(len(chunk))])
        except Exception as e:
            print(f"aliased search chunk failed at {s}: {e}", flush=True)
            out.extend([None] * len(chunk))
    return out

PR_FIELDS = ("number title body createdAt mergedAt headRefName author{login} authorAssociation mergedBy{login} "
             "closingIssuesReferences(first:5){nodes{id number title url createdAt}} "
             "comments(first:30){nodes{author{login} createdAt}} "
             "reviews(first:30){nodes{author{login} submittedAt}}")

def pr_batch(fulls):
    out = {}
    for s in range(0, len(fulls), 10):
        chunk = fulls[s:s+10]
        parts = []
        for i, full in enumerate(chunk):
            owner, name = full.split("/", 1)
            parts.append(f'r{i}: repository(owner:"{owner}",name:"{name}"){{ pullRequests(states:MERGED,first:30,orderBy:{{field:CREATED_AT,direction:DESC}}){{ nodes{{ {PR_FIELDS} }} }} }}')
        data = gql("query{ " + " ".join(parts) + " rateLimit{remaining} }")
        for i, full in enumerate(chunk):
            nodes = (((data.get(f"r{i}") or {}).get("pullRequests") or {}).get("nodes") or [])
            kept = []
            for n in nodes:
                m = parse_dt(n.get("mergedAt"))
                if m and m >= CUTOFF and (n.get("author") or {}).get("login"):
                    kept.append(n)
            out[full.lower()] = kept
        print(f"prs: {min(s+10,len(fulls))}/{len(fulls)} repos (rate remaining {((data.get('rateLimit') or {}).get('remaining'))})", flush=True)
    return out

ISSUE_FIELDS = (
    "number title url createdAt closedAt stateReason author{login} authorAssociation "
    "comments(first:50){nodes{author{login} createdAt body}} "
    "timelineItems(first:100,itemTypes:[ASSIGNED_EVENT,CLOSED_EVENT,CROSS_REFERENCED_EVENT]){nodes{"
    "... on AssignedEvent{createdAt actor{login} assignee{... on User{login}}} "
    "... on ClosedEvent{createdAt actor{login}} "
    "... on CrossReferencedEvent{source{... on PullRequest{number url title createdAt mergedAt merged author{login} authorAssociation mergedBy{login}}}}"
    "}}")

def closed_issue_batch(fulls):
    """fulls -> {lower_full: [closed issue nodes within 365d]} newest 50 by update.
    Chunks of 3 repos run in parallel (8 workers): each call is heavy
    (50 issues x comments x timeline), serial execution takes ~1h for 200 repos."""
    chunks = [fulls[s:s+3] for s in range(0, len(fulls), 3)]
    def work(chunk):
        parts = []
        for i, full in enumerate(chunk):
            owner, name = full.split("/", 1)
            parts.append(f'r{i}: repository(owner:"{owner}",name:"{name}"){{ issues(states:CLOSED,first:50,orderBy:{{field:UPDATED_AT,direction:DESC}}){{ nodes{{ {ISSUE_FIELDS} }} }} }}')
        try:
            data = gql("query{ " + " ".join(parts) + " }")
        except Exception as e:
            print(f"closed issues chunk failed {chunk}: {e}", flush=True)
            return {full.lower(): [] for full in chunk}
        out = {}
        for i, full in enumerate(chunk):
            nodes = (((data.get(f"r{i}") or {}).get("issues") or {}).get("nodes") or [])
            out[full.lower()] = [n for n in nodes if (c := parse_dt(n.get("closedAt"))) and c >= CUTOFF]
        return out
    out, done = {}, 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        for part in ex.map(work, chunks):
            out.update(part); done += len(part)
            print(f"closed issues: {done}/{len(fulls)} repos", flush=True)
    return out

def analyze_take(issues, pr_template_url, pr_checklist):
    """Closed-issue based 'how newcomers take an issue' analysis.
    Excludes core self-merges (PR author == mergedBy)."""
    completed = not_planned = without_pr = resolved_pr = newcomer_resolved = core_excluded = 0
    claimed = checked = maint_assigned = direct = reporter_fixed = 0
    to_claim, claim_to_pr, to_close, examples = [], [], [], []

    def claim_phrase(body):
        b = (body or "").lower()
        return any(p in b for p in CLAIM_PHRASES)

    for iss in issues:
        if not iss: continue
        reason = iss.get("stateReason")
        if reason == "COMPLETED": completed += 1
        elif reason == "NOT_PLANNED": not_planned += 1
        tl = (((iss.get("timelineItems") or {}).get("nodes")) or [])
        cross = []
        for ev in tl:
            if not ev: continue
            src = ev.get("source")
            if src and src.get("number") is not None:
                cross.append(src)
        merged = [p for p in cross if p.get("merged")]
        if merged: resolved_pr += 1
        newcomer = [p for p in merged if ((p.get("author") or {}).get("login")) != ((p.get("mergedBy") or {}).get("login"))]
        if merged and not newcomer:
            core_excluded += 1; continue
        if not newcomer:
            without_pr += 1; continue
        newcomer_resolved += 1
        pr = sorted(newcomer, key=lambda p: p.get("mergedAt") or "")[0]
        prauthor = (pr.get("author") or {}).get("login") or ""
        iss_author = (iss.get("author") or {}).get("login") or ""
        if prauthor and prauthor == iss_author: reporter_fixed += 1
        pr_created = parse_dt(pr.get("createdAt"))
        claim_time, evidence, how, maint = None, None, "direct_pr", False
        for ev in tl:
            if not ev: continue
            assignee = ((ev.get("assignee") or {}).get("login"))
            if assignee != prauthor: continue
            t = parse_dt(ev.get("createdAt"))
            if t and pr_created and t < pr_created and (claim_time is None or t < claim_time):
                actor = ((ev.get("actor") or {}).get("login")) or ""
                maint = bool(actor and actor != assignee)
                claim_time, how = t, ("maintainer_assigned" if maint else "self_assigned")
                evidence = f"Assigned by @{actor}" if maint else f"Assigned to @{prauthor}"
        for c in (((iss.get("comments") or {}).get("nodes")) or []):
            if not c or ((c.get("author") or {}).get("login")) != prauthor: continue
            t = parse_dt(c.get("createdAt"))
            if t and pr_created and t < pr_created and claim_phrase(c.get("body")):
                if claim_time is None or t < claim_time:
                    claim_time, how, maint = t, "claimed_comment", False
                    evidence = (c.get("body") or "").strip()[:140].replace("\n", " ")
                break
        checked += 1
        created = parse_dt(iss.get("createdAt")); closed = parse_dt(iss.get("closedAt"))
        if claim_time:
            claimed += 1
            if maint: maint_assigned += 1
            if created: to_claim.append((claim_time - created).total_seconds() / 3600)
            if pr_created: claim_to_pr.append((pr_created - claim_time).total_seconds() / 3600)
        else:
            direct += 1
        if created and closed: to_close.append((closed - created).total_seconds() / 86400)
        if len(examples) < 10:
            examples.append({"issue_number": iss["number"], "issue_url": iss.get("url"),
                             "issue_title": iss.get("title"), "state_reason": reason,
                             "taken_by_login": prauthor, "pr_number": pr["number"], "pr_url": pr.get("url"),
                             "how": how, "claimed_before_pr": bool(claim_time), "claim_evidence": evidence})
    pct = round(claimed / checked * 100) if checked else None
    def med(vals, nd=1):
        return round(statistics.median(vals), nd) if len(vals) >= 5 else None
    sample = len(issues)
    steps = ["Take an existing open issue — don't open a new issue for the same work."]
    if newcomer_resolved == 0:
        steps.append("Recent closed issues here rarely end in a newcomer PR — read the whole thread and ask a maintainer before taking one.")
    elif pct is not None and pct >= 50:
        if maint_assigned and maint_assigned * 2 >= claimed:
            steps.append(f"Maintainers assign here: {maint_assigned} of {checked} newcomer fixes were assigned to the contributor before their PR. Ask in a comment, wait to be assigned, then start.")
        else:
            steps.append(f"Claim first: {pct}% ({claimed}/{checked}) claimed the issue before their PR. Comment that you'll take it, then start.")
    elif pct:
        steps.append(f"Claiming is optional but happens ({pct}%, {claimed}/{checked}). A short “I'll take this” comment still prevents duplicate work.")
    else:
        steps.append("Direct PR works here: newcomer fixes merged without a prior claim. Still leave a short note on the issue before starting.")
    if sample and without_pr / sample >= 0.4:
        steps.append(f"Careful: {without_pr} of {sample} recent closed issues ended without a PR (wontfix / duplicate / stale). Pick labelled, recently active issues and check the last maintainer comment before taking one.")
    if newcomer_resolved and reporter_fixed / newcomer_resolved >= 0.3:
        steps.append("Many fixes come from the issue reporter themselves — if you filed it and know the fix, link your PR to your own issue.")
    steps.append("Link the PR to the issue (Fixes #N) so it closes automatically on merge.")
    return {
        "method": "From newest 50 closed issues (closed within 365d): followed cross-referenced PRs; excluded self-merged PRs (PR author = mergedBy, i.e. core); a newcomer take = merged PR by someone else — checked assignment/claim comment before PR creation.",
        "sample_size": sample, "completed_count": completed, "not_planned_count": not_planned,
        "closed_without_pr_count": without_pr, "resolved_by_pr_count": resolved_pr,
        "resolved_by_newcomer_pr_count": newcomer_resolved,
        "excluded_core_self_merged_count": core_excluded,
        "claim_checked_count": checked, "claimed_before_pr_count": claimed,
        "claim_first_share_pct": pct, "maintainer_assigned_count": maint_assigned,
        "direct_pr_count": direct, "reporter_fixed_count": reporter_fixed,
        "median_hours_to_claim": med(to_claim), "median_hours_claim_to_pr": med(claim_to_pr),
        "median_days_issue_to_close": med(to_close),
        # compat + template links (template is reference only, not a step)
        "linked_first_time_merged_count": newcomer_resolved,
        "claim_checked_count": checked,
        "pr_template_url": pr_template_url, "pr_template_checklist": pr_checklist,
        "steps_take_issue": steps, "steps_issue_to_pr": steps,
        "examples": examples,
    }

# ---------------- issue -> PR flow (claim detection) ----------------
CLAIM_PHRASES = ["i'd like to work", "i would like to work", "i want to work", "i'll work on",
                 "i will work on", "working on this", "can i work", "can i take", "i'd like to take",
                 "i would like to take", "please assign", "assign me", "i am working on", "i'm working on",
                 "i'll take this", "i will take this", "claiming this", "i can work on"]

def issue_flow_batch(items):
    """items: dicts {key:(lower_full,pr_number), author, pr_created_at(str), issue_id}
    Returns {key: {claimed: bool, evidence: str|None}} — claimed = author was assigned
    the linked issue, or left a claim comment, BEFORE opening the PR."""
    out = {}
    for s in range(0, len(items), 20):
        chunk = items[s:s+20]
        parts = []
        for i, it in enumerate(chunk):
            parts.append(
                f'i{i}: node(id:"{it["issue_id"]}"){{ ... on Issue{{ '
                'comments(first:100){nodes{author{login} createdAt body}} '
                'timelineItems(first:100,itemTypes:[ASSIGNED_EVENT]){nodes{... on AssignedEvent{createdAt assignee{... on User{login}}}}} '
                '} }')
        try:
            data = gql("query{ " + " ".join(parts) + " }")
        except Exception as e:
            print(f"issue flow chunk failed at {s}: {e}", flush=True); continue
        for i, it in enumerate(chunk):
            node = data.get(f"i{i}") or {}
            pr_created = parse_dt(it["pr_created_at"])
            claimed, evidence = False, None
            for ev in (((node.get("timelineItems") or {}).get("nodes")) or []):
                if ((ev.get("assignee") or {}).get("login")) == it["author"]:
                    t = parse_dt(ev.get("createdAt"))
                    if t and pr_created and t < pr_created:
                        claimed, evidence = True, f"Assigned to @{it['author']} before opening the PR"
                        break
            if not claimed:
                for c in (((node.get("comments") or {}).get("nodes")) or []):
                    if ((c.get("author") or {}).get("login")) != it["author"]: continue
                    t = parse_dt(c.get("createdAt"))
                    body = (c.get("body") or "").strip()
                    if t and pr_created and t < pr_created and any(p in body.lower() for p in CLAIM_PHRASES):
                        claimed, evidence = True, body[:160].replace("\n", " ")
                        break
            out[it["key"]] = {"claimed": claimed, "evidence": evidence}
    return out

def issue_lookup_batch(items):
    """items: [{key, full, number}] -> {key: issue node{id,number,title,url,createdAt}} via aliased repository(issue(number))."""
    out = {}
    for s in range(0, len(items), 20):
        chunk = items[s:s+20]
        parts = []
        for i, it in enumerate(chunk):
            owner, name = it["full"].split("/", 1)
            parts.append(f'i{i}: repository(owner:"{owner}",name:"{name}"){{ issue(number:{it["number"]}){{id number title url createdAt}} }}')
        try:
            data = gql("query{ " + " ".join(parts) + " }")
        except Exception as e:
            print(f"issue lookup chunk failed at {s}: {e}", flush=True); continue
        for i, it in enumerate(chunk):
            iss = ((data.get(f"i{i}") or {}).get("issue")) or None
            if iss and iss.get("id"):
                out[it["key"]] = iss
    return out

# ---------------- contributing guide ----------------
GUIDE_PATHS = ["CONTRIBUTING.md", ".github/CONTRIBUTING.md", "CONTRIBUTING", ".github/contributing.md",
               "contributing.md", "CONTRIBUTING.rst", "docs/contributing.rst", "docs/CONTRIBUTING.rst",
               "docs/CONTRIBUTING.md", "docs/source/CONTRIBUTING.md", "docs/contribute.md"]
def fetch_guide(full, branch):
    text, guide_url = "", None
    for p in GUIDE_PATHS:
        u = f"https://raw.githubusercontent.com/{full}/{branch}/{p}"
        try:
            with urllib.request.urlopen(u, timeout=10) as r:
                if r.status == 200:
                    text = r.read().decode("utf-8", "ignore"); guide_url = f"https://github.com/{full}/blob/{branch}/{p}"; break
        except Exception:
            continue
    if not text:
        # Fallback: community/profile (also catches org-level .github guides,
        # whose html_url we record even when the text lives in another repo)
        try:
            prof = req(f"/repos/{full}/community/profile")
            f = (prof.get("files") or {}).get("contributing") or {}
            if f.get("html_url"):
                guide_url = f["html_url"]
            path = f.get("path")
            if path and f"/{full.split('/')[0]}/{full.split('/')[1]}/" in (f.get("html_url") or ""):
                u = f"https://raw.githubusercontent.com/{full}/{branch}/{path}"
                with urllib.request.urlopen(u, timeout=10) as r:
                    text = r.read().decode("utf-8", "ignore")
        except Exception:
            pass
    steps = []
    for line in text.splitlines():
        m = re.match(r"\s*(?:[-*+]|\d+[.)])\s+(.+)", line)
        if m:
            s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", m.group(1)).strip(" `*")
            s = re.sub(r"<[^>]+>", "", s)
            if 25 <= len(s) <= 180 and any(k in s.lower() for k in
                    ["fork", "clone", "install", "test", "branch", "commit", "pull request", "run", "make", "npm", "pip", "poetry", "docs"]):
                steps.append(s)
        if len(steps) >= 6: break
    low = text.lower()
    requires_cla = (("contributor license agreement" in low or re.search(r"\bcla\b", low) is not None
                     or "developer certificate of origin" in low or re.search(r"\bdco\b", low) is not None)
                    if text else None)
    # PR template (claim/checklist conventions live there)
    pr_template_url, pr_checklist = None, []
    for p in [".github/pull_request_template.md", "PULL_REQUEST_TEMPLATE.md",
              ".github/PULL_REQUEST_TEMPLATE.md", "docs/pull_request_template.md"]:
        u = f"https://raw.githubusercontent.com/{full}/{branch}/{p}"
        try:
            with urllib.request.urlopen(u, timeout=10) as r:
                if r.status == 200:
                    ttxt = r.read().decode("utf-8", "ignore")
                    pr_template_url = f"https://github.com/{full}/blob/{branch}/{p}"
                    for line in ttxt.splitlines():
                        m = re.match(r"\s*[-*+]\s+\[[ xX]\]\s+(.+)", line)
                        if m:
                            item = re.sub(r"<[^>]+>", "", m.group(1)).strip()
                            if 8 <= len(item) <= 160: pr_checklist.append(item)
                    break
        except Exception:
            continue
    return guide_url, text[:4000], steps, requires_cla, pr_template_url, pr_checklist[:8]

def fallback_steps():
    return ["Fork the repository, create a topic branch, and make a focused change.",
            "Run the project's test suite locally before opening a pull request.",
            "Open a PR describing the problem, your change, and how you tested it."]

# ---------------- main ----------------
def main():
    seeds = seed_names()
    print(f"seeds total {len(seeds)}, fetching metadata...", flush=True)
    metas = meta_batch(seeds)
    cands = []
    for full in seeds:
        m = metas.get(full.lower())
        if not m or m.get("isArchived"): continue
        if (m.get("stargazerCount") or 0) < 10000: continue
        cands.append((full, m))
    curated = [(f, m) for f, m in cands if f.lower() in CURATED_MAP]
    rest = sorted([(f, m) for f, m in cands if f.lower() not in CURATED_MAP],
                  key=lambda x: -x[1].get("stargazerCount", 0))
    ordered = curated + rest
    take = ordered[:TARGET + 10]
    # dedupe by canonical nameWithOwner (seeds contain renames, e.g. tiangolo/fastapi -> fastapi/fastapi)
    seen_c, deduped = set(), []
    for f, m in take:
        c = (m.get("nameWithOwner") or f).lower()
        if c in seen_c: continue
        seen_c.add(c); deduped.append((f, m))
    if len(deduped) < TARGET:
        for f, m in ordered[TARGET + 10:]:
            if len(deduped) >= TARGET + 10: break
            c = (m.get("nameWithOwner") or f).lower()
            if c in seen_c: continue
            seen_c.add(c); deduped.append((f, m))
    take = deduped
    print(f"candidates >=10k non-archived: {len(cands)}; researching {len(take)} (target {TARGET})", flush=True)
    fulls = [f for f, _ in take]
    meta_by_lower = {f.lower(): m for f, m in take}

    pairs, index = [], []
    for full in fulls:
        for lab in ALL_LABELS:
            esc = lab.replace('"', '')
            pairs.append(f"repo:{full} is:issue is:open label:\\\"{esc}\\\"")
            index.append((full.lower(), lab))
    counts_list = aliased_search_counts(pairs)
    label_counts = {f.lower(): {} for f in fulls}
    for (fl, lab), c in zip(index, counts_list):
        label_counts[fl][lab] = c or 0
    print("label counts done", flush=True)

    guides = {}
    def one(full):
        m = meta_by_lower[full.lower()]
        branch = ((m.get("defaultBranchRef") or {}).get("name")) or "HEAD"
        return full.lower(), (fetch_guide(full, branch), branch)
    with ThreadPoolExecutor(max_workers=8) as ex:
        for fl, gv in ex.map(one, fulls):
            guides[fl] = gv
    print("guides done", flush=True)

    prs = pr_batch(fulls)
    prior_pairs, prior_index = [], []
    for full in fulls:
        for n in prs.get(full.lower(), []):
            prior_pairs.append(f"repo:{full} is:pr author:{n['author']['login']} created:<{n['createdAt']}")
            prior_index.append((full.lower(), n["number"]))
    prior_counts_list = aliased_search_counts(prior_pairs)
    prior_counts = {idx: c for idx, c in zip(prior_index, prior_counts_list)}
    print("prior-PR checks done", flush=True)

    closed = closed_issue_batch(fulls)
    print("closed-issue take analysis data done", flush=True)

    records = []
    for full in fulls:
        fl = full.lower()
        m = meta_by_lower[fl]
        lc = label_counts.get(fl, {})
        gfi = sum(lc.get(l, 0) for l in GFI_LABELS)
        hw = sum(lc.get(l, 0) for l in HW_LABELS)
        doc = lc.get("documentation", 0)
        (guide_url, guide_text, steps, requires_cla, pr_template_url, pr_checklist), branch = guides[fl]
        if not steps: steps = fallback_steps()
        nodes = prs.get(fl, [])
        first_resp_hours, merge_hours, examples, ft_count = [], [], [], 0
        for n in nodes:
            if prior_counts.get((fl, n["number"])) != 0: continue
            # exclude core self-merges (PR author == mergedBy) from newcomer counts
            if ((n.get("mergedBy") or {}).get("login")) == n["author"]["login"]: continue
            ft_count += 1
            refs = (((n.get("closingIssuesReferences") or {}).get("nodes")) or [])
            author = n["author"]["login"]
            created, merged = parse_dt(n["createdAt"]), parse_dt(n["mergedAt"])
            resp = None
            for c in ((n.get("comments") or {}).get("nodes") or []):
                if ((c.get("author") or {}).get("login")) != author:
                    resp = parse_dt(c.get("createdAt")); break
            for rv in ((n.get("reviews") or {}).get("nodes") or []):
                if ((rv.get("author") or {}).get("login")) != author:
                    t = parse_dt(rv.get("submittedAt"))
                    if t and (resp is None or t < resp): resp = t
            rh = round((resp - created).total_seconds() / 3600, 1) if resp and created else None
            mh = round((merged - created).total_seconds() / 3600, 1) if merged and created else None
            if rh is not None: first_resp_hours.append(rh)
            if mh is not None: merge_hours.append(mh)
            if len(examples) < 10:
                examples.append({"number": n["number"], "title": n.get("title", ""),
                                 "url": f"https://github.com/{m.get('nameWithOwner', full)}/pull/{n['number']}",
                                 "author_login": author, "merged_at": n.get("mergedAt"),
                                 "linked_issue_number": refs[0]["number"] if refs else None,
                                 "linked_issue_url": refs[0].get("url") if refs else None,
                                 "claimed_before_pr": None,
                                 "time_to_first_response_hours": rh, "time_to_merge_hours": mh})
        sparse = ft_count < 5
        med_resp = None if sparse else median_or_none(first_resp_hours)
        med_merge_d = None if sparse else (round(statistics.median(merge_hours) / 24, 1) if merge_hours else None)
        stats = {"sample_size": len(nodes), "sample_window_days": 365,
                 "first_time_merged_count": ft_count,
                 "median_hours_first_response": med_resp, "median_days_to_merge": med_merge_d,
                 "computed_at": NOW.isoformat(),
                 "method": "Newest 30 merged PRs (merged within 365d) via GraphQL; first-timer = aliased search finds no earlier PR by same author in repo before this PR's creation, excluding self-merged PRs (author = mergedBy = core); first response = earliest non-author comment/review. Medians null if <5 first-timers.",
                 "examples": examples}
        try:
            issue_to_pr_flow = analyze_take(closed.get(fl, []), pr_template_url, pr_checklist)
        except Exception as e:
            print(f"analyze_take failed for {full}: {e}; using empty take flow", flush=True)
            issue_to_pr_flow = analyze_take([], pr_template_url, pr_checklist)
        if fl in CURATED_MAP:
            difficulty, difficulty_reason = CURATED_MAP[fl]
        else:
            if ft_count >= 5 and med_merge_d is not None:
                difficulty = 1 if med_merge_d <= 2 else (2 if med_merge_d <= 14 else 3)
            elif ft_count >= 1:
                difficulty = 2
            else:
                difficulty = 3
            difficulty_reason = (f"Heuristic from newcomer sample: {ft_count} first-timer merged PRs "
                                 f"in newest {len(nodes)} merged PRs (365d window).")
        canon = m.get("nameWithOwner") or full
        base = f"https://github.com/{canon}/issues?q=is%3Aissue+is%3Aopen+"
        ways = []
        if gfi: ways.append({"type": "code", "title": "Fix a newcomer-labelled issue",
            "description": "Open issues with beginner labels (good first issue / beginner-friendly / easy / easy pickings / first-timers-only…) — count is the sum across those labels; the link opens the canonical 'good first issue' label search.",
            "labels": ["good first issue"], "open_count": gfi,
            "search_url": base + "label%3A%22good+first+issue%22", "difficulty": 1})
        if hw: ways.append({"type": "code", "title": "Pick up a 'help wanted' issue",
            "description": "Broader maintainer-flagged help-wanted work (count summed across help wanted / help-wanted / up-for-grabs labels).",
            "labels": ["help wanted"], "open_count": hw,
            "search_url": base + "label%3A%22help+wanted%22", "difficulty": difficulty})
        if doc: ways.append({"type": "docs", "title": "Improve documentation",
            "description": "Open documentation issues — often the fastest first merged PR.",
            "labels": ["documentation"], "open_count": doc,
            "search_url": base + "label%3Adocumentation", "difficulty": 1})
        ways.append({"type": "triage", "title": "Triage and reproduce issues",
            "description": "Confirm bug reports, add minimal reproductions, and improve issue titles — valued before code.",
            "labels": [], "open_count": None, "search_url": m.get("url") + "/issues", "difficulty": 1})
        records.append({
            "id": canon.lower().replace("/", "--"), "name": m.get("name"), "full_name": canon,
            "owner": ((m.get("owner") or {}).get("login")), "repo_url": m.get("url"),
            "description": m.get("description"),
            "primary_language": ((m.get("primaryLanguage") or {}).get("name")),
            "languages": [x["name"] for x in (((m.get("languages") or {}).get("nodes")) or []) if x.get("name")],
            "topics": [x["topic"]["name"] for x in (((m.get("repositoryTopics") or {}).get("nodes")) or []) if (x.get("topic") or {}).get("name")],
            "license": ((m.get("licenseInfo") or {}).get("spdxId")),
            "stars": m.get("stargazerCount", 0), "forks": m.get("forkCount", 0),
            "open_issues": (((m.get("issues") or {}).get("totalCount")) or 0),
            "last_push_at": m.get("pushedAt"), "archived": bool(m.get("isArchived")),
            "homepage_url": m.get("homepageUrl") or None,
            "good_first_issue_count": gfi, "help_wanted_count": hw,
            "labels": GFI_LABELS + HW_LABELS + ["documentation"],
            "difficulty": difficulty, "difficulty_reason": difficulty_reason,
            "data_quality": "sparse" if sparse else ("partial" if not guide_url else "full"),
            "contributing": {"guide_url": guide_url, "steps": steps,
                             "prerequisites": ["GitHub account"], "gotchas": [],
                             "summary": (guide_text[:600].replace("\n", " ") if guide_text else None)},
            "requires_cla": requires_cla,
            "newcomer_stats": stats,
            "issue_to_pr_flow": issue_to_pr_flow,
            "ways_to_contribute": ways,
            "source": {"github_updated_at": m.get("updatedAt"), "analyzed_at": NOW.isoformat(), "analyzer_version": "hermes-radar-2"},
            "last_researched_at": NOW.date().isoformat(),
        })
    records = records[:TARGET]
    envelope = {"schema_version": 1, "generated_at": NOW.isoformat(), "projects": records}
    with open(OUT, "w") as f: json.dump(envelope, f, indent=2)
    print(f"Wrote {len(records)} projects -> {OUT}", flush=True)

if __name__ == "__main__":
    main()
