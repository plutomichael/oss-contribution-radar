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
    # Expansion to 400 projects: top repos by stars per language (>=10000 stars)
    for lang in ("Python", "JavaScript", "TypeScript", "Java", "Go", "Rust", "C++", "C",
                 "C#", "PHP", "Ruby", "Swift", "Kotlin", "Scala", "Shell", "Vue", "Dart",
                 "Lua", "Perl", "R", "Haskell", "Elixir", "Terraform", "HTML"):
        try:
            time.sleep(2.2)
            d = req("/search/repositories", {"q": f"stars:>=10000 language:{lang}", "sort": "stars",
                                             "order": "desc", "per_page": 100, "page": 1})
            for it in d.get("items") or []:
                add(it["full_name"])
        except Exception as e:
            print(f"seed language failed ({lang}): {e}", flush=True)
    print(f"seeds: after language search total {len(out)}", flush=True)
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
    "id number title url createdAt closedAt stateReason author{login} authorAssociation "
    "labels(first:20){nodes{name}} "
    "comments(first:50){nodes{author{login __typename} authorAssociation createdAt body}} "
    "timelineItems(first:100,itemTypes:[ASSIGNED_EVENT,CLOSED_EVENT,CROSS_REFERENCED_EVENT]){nodes{"
    "... on AssignedEvent{createdAt actor{login __typename} assignee{... on User{login}}} "
    "... on ClosedEvent{createdAt actor{login __typename}} "
    "... on CrossReferencedEvent{source{... on PullRequest{number url title createdAt mergedAt merged state author{login} authorAssociation mergedBy{login}}}}"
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

def gfi_closed_batch(fulls):
    """Closed issues carrying beginner labels: probe per-label counts first
    (cheap aliased totalCount), then fetch newest 50 by closedAt from the
    labels that actually exist. No 365d cutoff here — GFI-labelled closes are
    sparse in most repos, and the take pattern is what we measure.
    Parallel over repo pairs."""
    chunks = [fulls[s:s+2] for s in range(0, len(fulls), 2)]
    def work(chunk):
        # stage 1: probe counts per label
        parts = []
        for ri, full in enumerate(chunk):
            owner, name = full.split("/", 1)
            for li, lab in enumerate(GFI_LABELS):
                parts.append(f'c{ri}_{li}: repository(owner:"{owner}",name:"{name}"){{ issues(states:CLOSED,labels:["{lab}"],first:0){{totalCount}} }}')
        try:
            probe = gql("query{ " + " ".join(parts) + " }")
        except Exception as e:
            print(f"gfi probe failed {chunk}: {e}", flush=True)
            return {full.lower(): [] for full in chunk}
        active = {}  # ri -> up to 2 label idx with highest closed counts
        for ri in range(len(chunk)):
            scored = []
            for li in range(len(GFI_LABELS)):
                c = (((probe.get(f"c{ri}_{li}") or {}).get("issues") or {}).get("totalCount") or 0)
                if c > 0: scored.append((c, li))
            active[ri] = [li for _, li in sorted(scored, reverse=True)[:2]]
        if not any(active.values()):
            return {full.lower(): [] for full in chunk}
        # stage 2: fetch newest 30 from the top labels only; per-label fallback on failure
        data = {}
        for ri, full in enumerate(chunk):
            owner, name = full.split("/", 1)
            for li in active.get(ri, []):
                q = f'g{ri}_{li}: repository(owner:"{owner}",name:"{name}"){{ issues(states:CLOSED,labels:["{GFI_LABELS[li]}"],first:30,orderBy:{{field:UPDATED_AT,direction:DESC}}){{ nodes{{ {ISSUE_FIELDS} }} }} }}'
                try:
                    one = gql("query{ " + q + " }")
                    data[f"g{ri}_{li}"] = one.get(f"g{ri}_{li}")
                except Exception as e:
                    print(f"gfi fetch failed {full} label={GFI_LABELS[li]}: {e}", flush=True)
        out = {}
        for ri, full in enumerate(chunk):
            by_id = {}
            for li in active.get(ri, []):
                nodes = ((((data.get(f"g{ri}_{li}") or {}).get("issues") or {}).get("nodes")) or [])
                for n in nodes:
                    if n and n.get("id"):
                        by_id[n["id"]] = n
            kept = [n for n in by_id.values() if parse_dt(n.get("closedAt"))]
            kept.sort(key=lambda n: n.get("closedAt") or "", reverse=True)
            out[full.lower()] = kept[:50]
        return out
    out, done = {}, 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        for part in ex.map(work, chunks):
            out.update(part); done += len(part)
            print(f"gfi closed issues: {done}/{len(fulls)} repos", flush=True)
    return out

def analyze_take(issues, pr_template_url, pr_checklist):
    """Closed-issue based 'how newcomers take an issue' analysis (v3).

    Reconstructs each sampled closed issue's timeline: claim comments ->
    assignment -> cross-referenced PRs -> close. Excludes core self-merges
    (PR author == mergedBy). PRs without an attached issue never enter here
    (sample is issues first, by construction).
    Scope: good-first-issue labelled closed issues when >=10 exist in the
    sample, otherwise all sampled closed issues (scope recorded honestly).
    """
    CORE_ASSOC = {"MEMBER", "OWNER", "COLLABORATOR"}

    def is_core_assoc(a):
        return a in CORE_ASSOC

    def claim_match(body, author_login):
        b = (body or "").lower()
        if any(p in b for p in CLAIM_PHRASES):
            return True
        # greeting/mention + intent verb, e.g. "Hi! I'd like to work on this. May I be assigned?"
        if ("work" in b or "take" in b or "tackle" in b or "assign" in b or "contribut" in b):
            if b.strip().startswith(("hi", "hello", "hey")) or "@" in b:
                return True
        return False

    def actor_class(login, typename):
        if not login:
            return "unknown"
        if (typename or "") == "Bot" or login.lower().endswith("[bot]") or "bot" in login.lower():
            return "bot"
        return "person"

    all_issues = [i for i in issues if i]
    gfi_issues = []
    for iss in all_issues:
        labs = {((n.get("name") or "").lower()) for n in (((iss.get("labels") or {}).get("nodes")) or []) if n}
        if labs & {l.lower() for l in GFI_LABELS}:
            gfi_issues.append(iss)
    if len(gfi_issues) >= 10:
        sample_issues, scope = gfi_issues, "good_first_issue_labelled"
    else:
        sample_issues, scope = all_issues, "all_closed_issues"

    completed = not_planned = without_pr = resolved_pr = newcomer_resolved = core_excluded = 0
    claimed = checked = maint_assigned = self_assigned_n = direct = reporter_fixed = 0
    stuck_prs = 0
    paths = {"claimed_then_assigned": 0, "claimed_direct_pr": 0, "direct_pr_no_claim": 0,
             "core_took_over_after_claim": 0, "reporter_fixed": 0}
    claim_attempts = claim_success = 0
    closers = {"maintainer": 0, "bot": 0, "pr_author": 0, "other": 0}
    closer_bots = []
    bot_hints, assign_total, maint_init = [], 0, 0
    pr_first_count, mention_success = 0, 0
    to_claim, claim_to_pr, to_close, examples = [], [], [], []
    success_quotes, failed_claims = [], []

    for iss in sample_issues:
        reason = iss.get("stateReason")
        if reason == "COMPLETED": completed += 1
        elif reason == "NOT_PLANNED": not_planned += 1
        tl = [e for e in (((iss.get("timelineItems") or {}).get("nodes")) or []) if e]
        comments = [c for c in (((iss.get("comments") or {}).get("nodes")) or []) if c]
        iss_author = (iss.get("author") or {}).get("login") or ""
        iss_created = parse_dt(iss.get("createdAt"))
        iss_closed = parse_dt(iss.get("closedAt"))

        assigned_events = []
        closed_actor, closed_type = None, None
        cross = []
        for ev in tl:
            if ev.get("assignee") is not None or "assignee" in ev:
                assigned_events.append(ev)
            if "source" in ev and ev.get("source"):
                cross.append(ev["source"])
            # ClosedEvent has actor+createdAt and no source/assignee keys in our selection
            if ev.get("actor") and "assignee" not in ev and "source" not in ev:
                closed_actor = ((ev.get("actor") or {}).get("login"))
                closed_type = ((ev.get("actor") or {}).get("__typename"))
        merged_prs = [p for p in cross if p.get("merged")]
        if merged_prs: resolved_pr += 1
        # stuck external PRs (open, or closed unmerged) attached to this issue
        for p in cross:
            if not p.get("merged") and p.get("state") in ("OPEN", "CLOSED"):
                if not is_core_assoc(p.get("authorAssociation")):
                    stuck_prs += 1

        # external claim attempts on this issue
        claims = []  # (time, author, quote)
        for c in comments:
            _au = c.get("author") or {}
            cl = _au.get("login") or ""
            if not cl or (_au.get("__typename") or "") == "Bot" or is_core_assoc(c.get("authorAssociation")):
                continue
            if claim_match(c.get("body"), cl):
                claims.append((parse_dt(c.get("createdAt")), cl, (c.get("body") or "").strip()[:160].replace("\n", " ")))
        claims = [c for c in claims if c[0] is not None]
        claim_attempts += len({c[1] for c in claims})
        # assignment & bot-guidance patterns for THIS repo (independent of who resolved)
        for ev in tl:
            if "assignee" in ev:
                assign_total += 1
                _a = ((ev.get("actor") or {}).get("login")) or ""
                _s = ((ev.get("assignee") or {}).get("login")) or ""
                if _a and _s and _a != _s: maint_init += 1
        for c in comments:
            _au = c.get("author") or {}
            if (_au.get("__typename") or "") == "Bot" and "assign" in (c.get("body") or "").lower():
                if len(bot_hints) < 3:
                    bot_hints.append({"bot_login": _au.get("login"), "quote": (c.get("body") or "").strip()[:160].replace("\n", " "),
                                      "issue_number": iss["number"], "issue_url": iss.get("url")})

        newcomer_prs = [p for p in merged_prs
                        if ((p.get("author") or {}).get("login")) != ((p.get("mergedBy") or {}).get("login"))]
        core_prs = [p for p in merged_prs
                    if ((p.get("author") or {}).get("login")) == ((p.get("mergedBy") or {}).get("login"))
                    and ((p.get("author") or {}).get("login"))]
        if merged_prs and not newcomer_prs:
            core_excluded += 1
            # external claim(s) beaten by core resolution?
            if claims and core_prs:
                paths["core_took_over_after_claim"] += 1
                ca = claims[0]
                assignee_hint = ((core_prs[0].get("author") or {}).get("login"))
                failed_claims.append({"author_login": ca[1], "quote": ca[2],
                                      "issue_number": iss["number"], "issue_url": iss.get("url"),
                                      "outcome": f"taken by core @{assignee_hint} (merged PR #{core_prs[0]['number']})"})
            continue
        if not newcomer_prs:
            without_pr += 1
            for ca in claims[:1]:
                failed_claims.append({"author_login": ca[1], "quote": ca[2],
                                      "issue_number": iss["number"], "issue_url": iss.get("url"),
                                      "outcome": "issue closed without a PR by claimant"})
            continue

        newcomer_resolved += 1
        pr = sorted(newcomer_prs, key=lambda p: p.get("mergedAt") or "")[0]
        prauthor = (pr.get("author") or {}).get("login") or ""
        pr_created = parse_dt(pr.get("createdAt"))
        pr_assoc = pr.get("authorAssociation")
        is_reporter = bool(prauthor and prauthor == iss_author)
        if is_reporter: reporter_fixed += 1
        _prc = parse_dt(pr.get("createdAt"))
        if is_reporter and iss_created and _prc and iss_created > _prc:
            pr_first_count += 1

        # assignment to PR author before PR creation?
        assign_time, assign_by, maint = None, None, False
        for ev in assigned_events:
            assignee = ((ev.get("assignee") or {}).get("login"))
            if assignee != prauthor: continue
            t = parse_dt(ev.get("createdAt"))
            if t and pr_created and t < pr_created and (assign_time is None or t < assign_time):
                assign_time = t
                assign_by = ((ev.get("actor") or {}).get("login")) or ""
                maint = bool(assign_by and assign_by != assignee)
        # claim comment by PR author before PR creation?
        my_claims = [c for c in claims if c[1] == prauthor and pr_created and c[0] < pr_created]
        claim_time, evidence, how = None, None, "direct_pr"
        candidates = []
        if assign_time: candidates.append((assign_time, "assigned"))
        if my_claims: candidates.append((my_claims[0][0], "comment"))
        if candidates:
            claim_time = min(candidates)[0]
            if assign_time and (not my_claims or assign_time <= my_claims[0][0]):
                how = "maintainer_assigned" if maint else "self_assigned"
                evidence = f"Assigned by @{assign_by}" if maint else f"Assigned to @{prauthor}"
            else:
                how = "claimed_comment"
                evidence = my_claims[0][2]
        checked += 1
        if claim_time:
            claimed += 1
            if how == "maintainer_assigned": maint_assigned += 1
            elif how == "self_assigned": self_assigned_n += 1
            if iss_created: to_claim.append((claim_time - iss_created).total_seconds() / 3600)
            if pr_created: claim_to_pr.append((pr_created - claim_time).total_seconds() / 3600)
            claim_success += 1
            if how == "maintainer_assigned":
                paths["claimed_then_assigned"] += 1
            elif how == "self_assigned":
                paths["claimed_then_assigned"] += 1
            else:
                paths["claimed_direct_pr"] += 1
            if my_claims and len(success_quotes) < 6:
                if "@" in my_claims[0][2]: mention_success += 1
                success_quotes.append({"author_login": prauthor, "quote": my_claims[0][2],
                                       "issue_number": iss["number"], "issue_url": iss.get("url"),
                                       "pr_number": pr["number"], "pr_url": pr.get("url")})
        else:
            direct += 1
            paths["direct_pr_no_claim"] += 1
        if is_reporter:
            # reporter-fix is its own path bucket on top (still counted in claim stats above)
            pass
        # failed claims by others on this (successfully resolved) issue
        for ca in claims:
            if ca[1] != prauthor and len(failed_claims) < 10:
                failed_claims.append({"author_login": ca[1], "quote": ca[2],
                                      "issue_number": iss["number"], "issue_url": iss.get("url"),
                                      "outcome": f"resolved by @{prauthor} (PR #{pr['number']})"})
        # closer classification
        if closed_actor:
            if actor_class(closed_actor, closed_type) == "bot":
                closers["bot"] += 1
                if closed_actor not in closer_bots: closer_bots.append(closed_actor)
            elif closed_actor == prauthor:
                closers["pr_author"] += 1
            else:
                closers["maintainer"] += 1
        else:
            closers["other"] += 1
        if iss_created and iss_closed: to_close.append((iss_closed - iss_created).total_seconds() / 86400)
        if len(examples) < 10:
            examples.append({"issue_number": iss["number"], "issue_url": iss.get("url"),
                             "issue_title": iss.get("title"), "state_reason": reason,
                             "taken_by_login": prauthor, "pr_number": pr["number"], "pr_url": pr.get("url"),
                             "how": how, "claimed_before_pr": bool(claim_time), "claim_evidence": evidence})

    pct = round(claimed / checked * 100) if checked else None
    claim_success_pct = round(claim_success / claim_attempts * 100) if claim_attempts else None

    def med(vals, nd=1):
        return round(statistics.median(vals), nd) if len(vals) >= 5 else None

    sample = len(sample_issues)
    # dominant closer description
    closer_desc = None
    if newcomer_resolved:
        top_clo = max(closers, key=lambda k: closers[k])
        if closers[top_clo] > 0:
            if top_clo == "bot":
                closer_desc = f"usually a bot ({', '.join('@'+b for b in closer_bots[:2])}) posts the release/close"
            elif top_clo == "maintainer":
                closer_desc = "usually a maintainer closes it after merge"
            elif top_clo == "pr_author":
                closer_desc = "usually the PR author closes it on merge"
            else:
                closer_desc = "the closer varies"

    # --- repo-specific narrative (summary) from this repo's own evidence ---
    quotes = success_quotes[:2]
    sent = []
    if newcomer_resolved == 0:
        sent.append(f"No newcomer PR resolved any of the {sample} sampled closed issues here"
                    + (" (good-first-issue labelled)" if scope == "good_first_issue_labelled" else "")
                    + f" — {without_pr} closed without a PR, {core_excluded} by core self-merge.")
    elif maint_assigned and maint_assigned * 2 >= max(claimed, 1):
        sent.append(f"No claim bot here — newcomers comment to ask for assignment and maintainers assign manually "
                    f"({maint_assigned} of {checked} newcomer fixes were maintainer-assigned).")
        for q in quotes[:1]:
            sent.append(f"A successful claim: “{q['quote']}” — @{q['author_login']} on #{q['issue_number']}.")
    elif claimed and claimed * 2 >= checked:
        sent.append(f"Claiming is the norm here: {claimed}/{checked} newcomer fixes claimed the issue first"
                    + (f" ({maint_assigned} by maintainer assignment)." if maint_assigned else " by comment."))
        for q in quotes[:1]:
            sent.append(f"A successful claim: “{q['quote']}” — @{q['author_login']} on #{q['issue_number']}.")
    elif direct and direct >= claimed:
        sent.append(f"Direct PR is the usual path here: {direct}/{checked} newcomer fixes merged without a prior claim "
                    f"(claims still happen in {claimed} cases).")
    else:
        sent.append(f"Mixed pattern: {claimed}/{checked} newcomer fixes claimed first, {direct} went direct.")
    if failed_claims:
        f0 = failed_claims[0]
        sent.append(f"Failed claims happen ({len(failed_claims)} recorded): e.g. @{f0['author_login']} "
                    f"asked on #{f0['issue_number']} but it ended: {f0['outcome']}.")
    if stuck_prs:
        sent.append(f"{stuck_prs} external PR(s) attached to these issues stayed unmerged — opening a PR alone doesn't guarantee a merge.")
    if bot_hints:
        b0 = bot_hints[0]
        sent.append(f"Bot-assisted claiming exists: @{b0['bot_login']} posts guidance (“{b0['quote'][:100]}”) on #{b0['issue_number']}.")
    if pr_first_count >= 2:
        sent.append(f"{pr_first_count} fix(es) arrived PR-first (issue created after the PR to track it) — the linked-issue path above is the measured newcomer route.")
    if assign_total == 0 and newcomer_resolved:
        sent.append("No assignments were observed in this sample — claiming here is just a comment, there is no assign step to wait for.")
    if closer_desc and newcomer_resolved:
        sent.append(f"After assignment/work, the fix lands as a linked PR (Fixes #N) and {closer_desc}.")
    summary = " ".join(sent)

    # --- repo-specific take steps (only the taking part, from evidence) ---
    steps = ["Take an existing open issue — don't open a new issue for the same work."]
    if newcomer_resolved == 0:
        steps.append("No newcomer-PR pattern in recent closed issues — read the whole thread and ask a maintainer before taking one." if not closer_desc else
                     "Recent issues here rarely end in a newcomer PR — ask a maintainer before taking one.")
    elif maint_assigned and maint_assigned * 2 >= max(claimed, 1):
        q = quotes[0] if quotes else None
        steps.append(f"Comment to ask for assignment" + (f", like “{q['quote']}” (@{q['author_login']})" if q else "") +
                     f" — maintainers assign manually here ({maint_assigned} cases). Wait for the assignment, then start.")
    elif claimed and claimed * 2 >= checked:
        q = quotes[0] if quotes else None
        steps.append(f"Claim first with a short comment" + (f", like “{q['quote']}” (@{q['author_login']})" if q else "") +
                     f" — {claimed}/{checked} newcomer fixes here claimed before their PR.")
    elif direct:
        steps.append(f"Direct PR is accepted here ({direct}/{checked} newcomer fixes had no prior claim), but leave a short note on the issue first so nobody duplicates the work.")
    if failed_claims and newcomer_resolved:
        steps.append(f"Claim fresh issues early: {len(failed_claims)} claim(s) in sample didn't convert (e.g. beaten to the assignment).")
    if stuck_prs:
        steps.append(f"Shepherd your PR: {stuck_prs} external PR(s) in sample stayed unmerged.")
    if assign_total == 0 and newcomer_resolved:
        steps.append("No assignments observed here — don't wait to be assigned; a claim comment is just a heads-up.")
    if bot_hints:
        steps.append(f"Follow bot guidance when it appears: @{bot_hints[0]['bot_login']} explains claiming on #{bot_hints[0]['issue_number']}.")
    if mention_success >= 2:
        steps.append("Successful claims here often @mention a maintainer/triager — do the same instead of a bare “I'll take this”.")
    if closer_desc:
        steps.append(f"Link the PR to the issue (Fixes #N) — on merge it auto-closes; {closer_desc}.")
    else:
        steps.append("Link the PR to the issue (Fixes #N) so it closes automatically on merge.")

    return {
        "method": "From recent closed issues (good-first-issue labelled when >=10 available, else all closed): reconstructed each issue's timeline (claim comments -> assignment -> cross-referenced PR -> close); excluded core self-merges (PR author = mergedBy). Only issues with an attached PR count as taken; unattached PRs are ignored.",
        "sample_scope": scope,
        "sample_size": sample,
        "good_first_labelled_count": len(gfi_issues),
        "completed_count": completed, "not_planned_count": not_planned,
        "closed_without_pr_count": without_pr, "resolved_by_pr_count": resolved_pr,
        "resolved_by_newcomer_pr_count": newcomer_resolved,
        "excluded_core_self_merged_count": core_excluded,
        "paths": paths,
        "claim_attempts": claim_attempts, "claim_success_count": claim_success,
        "claim_success_pct": claim_success_pct,
        "stuck_external_pr_count": stuck_prs,
        "closers": closers, "closer_bots": closer_bots[:3],
        "assign_events_total": assign_total, "maintainer_initiated_assign_count": maint_init,
        "pr_first_issue_after_count": pr_first_count,
        "bot_guidance": bot_hints, "successful_claims_with_mention": mention_success,
        "claim_checked_count": checked, "claimed_before_pr_count": claimed,
        "claim_first_share_pct": pct, "maintainer_assigned_count": maint_assigned,
        "self_assigned_count": self_assigned_n,
        "direct_pr_count": direct, "reporter_fixed_count": reporter_fixed,
        "median_hours_to_claim": med(to_claim), "median_hours_claim_to_pr": med(claim_to_pr),
        "median_days_issue_to_close": med(to_close),
        "summary": summary,
        "successful_claims": success_quotes[:6],
        "failed_claims": failed_claims[:6],
        "linked_first_time_merged_count": newcomer_resolved,
        "pr_template_url": pr_template_url, "pr_template_checklist": pr_checklist,
        "steps_take_issue": steps, "steps_issue_to_pr": steps,
        "examples": examples,
    }


# ---------------- issue -> PR flow (claim detection) ----------------
CLAIM_PHRASES = ["i'd like to work", "i would like to work", "i want to work", "i'll work on",
                 "i will work on", "working on this", "can i work", "can i take", "i'd like to take",
                 "i would like to take", "please assign", "assign me", "i am working on", "i'm working on",
                 "i'll take this", "i will take this", "claiming this", "i can work on",
                 "may i be assigned", "is this open for", "open for external", "looking at tackling",
                 "looking into this", "tackle this", "take this up", "take up this", "work on this issue",
                 "i'll start working", "start working on", "willing to work", "as a new contributor",
                 "external contributor", "can i be assigned", "assign myself", "i'll take up"]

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
    # Expansion mode: keep every project already in the output file (in its
    # existing order), then fill with the highest-star new candidates.
    existing = []
    try:
        prev = json.load(open(OUT))
        prev_by = {(m.get("nameWithOwner") or f).lower(): (f, m) for f, m in cands}
        by_lower = {f.lower(): (f, m) for f, m in cands}
        for rec in prev.get("projects", []):
            fn = rec.get("full_name") or ""
            hit = prev_by.get(fn.lower()) or by_lower.get(fn.lower())
            if hit and hit[1].get("stargazerCount", 0) >= 10000:
                existing.append(hit)
        print(f"existing projects kept: {len(existing)}", flush=True)
    except Exception as e:
        print(f"existing load skipped: {e}", flush=True)
    existing_set = {id(m) for _, m in existing}
    ordered = curated + existing + [(f, m) for f, m in rest if id(m) not in existing_set]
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

    # Issue-linked first-timer PRs only: PR must attach to an existing issue
    # (closing keyword, or PR-body #N that resolves to a real issue). Attached
    # PRs without any issue link are excluded from newcomer counts/examples.
    linked_map, lookup_items = {}, []
    for full in fulls:
        fl = full.lower()
        for n in prs.get(fl, []):
            if prior_counts.get((fl, n["number"])) != 0: continue
            if ((n.get("mergedBy") or {}).get("login")) == n["author"]["login"]: continue
            refs = (((n.get("closingIssuesReferences") or {}).get("nodes")) or [])
            if refs and refs[0].get("number") is not None:
                linked_map[(fl, n["number"])] = refs[0]
            else:
                nums = [int(x) for x in re.findall(r"#(\d+)\b", n.get("body") or "") if int(x) != n["number"]]
                if nums:
                    lookup_items.append({"key": (fl, n["number"]), "full": full, "number": nums[0]})
    if lookup_items:
        found_map = issue_lookup_batch(lookup_items)
        for it in lookup_items:
            if it["key"] in found_map:
                linked_map[it["key"]] = found_map[it["key"]]
    print(f"issue-linked first-timer PRs: {len(linked_map)}", flush=True)

    closed_all = closed_issue_batch(fulls)
    closed_gfi = gfi_closed_batch(fulls)
    closed = {}
    for full in fulls:
        fl = full.lower()
        closed[fl] = closed_gfi.get(fl, []) if len(closed_gfi.get(fl, [])) >= 10 else closed_all.get(fl, [])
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
            # exclude PRs with no attached issue
            if (fl, n["number"]) not in linked_map: continue
            ft_count += 1
            refs = [linked_map[(fl, n["number"])]]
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
                 "method": "Newest 30 merged PRs (merged within 365d) via GraphQL; first-timer = aliased search finds no earlier PR by same author in repo before this PR's creation, excluding self-merged PRs (author = mergedBy = core) and PRs with no attached issue (closing keyword or body #N resolving to a real issue); first response = earliest non-author comment/review. Medians null if <5 such PRs.",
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
