#!/usr/bin/env python3
"""Generate per-repo evidence packs for qualitative take-issue reports.

This script does NO analysis/classification. It only fetches closed-issue
timelines (comments, assignments, cross-referenced PRs, closes) for a
sample (newest 12: good-first-issue labelled closes when >=8 exist, else
all closes) and writes them verbatim-ish (bodies truncated at 350 chars)
to reports/packs/<owner>--<repo>.json for an LLM/human to read.

Usage: python3 scripts/evidence_pack.py [owner/repo ...]
Default repo list: data/projects.json full_names.
"""
import importlib.util, json, os, sys
from datetime import datetime, timezone

HERE = os.path.dirname(__file__)
spec = importlib.util.spec_from_file_location("research", os.path.join(HERE, "research.py"))
res = importlib.util.module_from_spec(spec); spec.loader.exec_module(res)

OUTDIR = os.path.join(HERE, "..", "reports", "packs")
NOW = datetime.now(timezone.utc).isoformat()

def slug(full):
    return full.lower().replace("/", "--")

def pack_issue(n):
    comments = []
    for c in ((n.get("comments") or {}).get("nodes") or [])[:25]:
        if not c: continue
        body = (c.get("body") or "").strip()
        comments.append({
            "author": ((c.get("author") or {}).get("login")),
            "author_type": ((c.get("author") or {}).get("__typename")),
            "author_association": c.get("authorAssociation"),
            "created_at": c.get("createdAt"),
            "body": body[:350] + (" …[truncated]" if len(body) > 350 else ""),
        })
    timeline = []
    for ev in (((n.get("timelineItems") or {}).get("nodes")) or []):
        if not ev: continue
        if "assignee" in ev:
            timeline.append({"type": "ASSIGNED", "at": ev.get("createdAt"),
                             "actor": ((ev.get("actor") or {}).get("login")),
                             "assignee": ((ev.get("assignee") or {}).get("login"))})
        elif "source" in ev and ev.get("source"):
            p = ev["source"]
            timeline.append({"type": "CROSS_REF_PR", "at": p.get("createdAt"),
                             "pr": {"number": p.get("number"), "url": p.get("url"), "title": p.get("title"),
                                    "state": p.get("state"), "merged": p.get("merged"),
                                    "author": ((p.get("author") or {}).get("login")),
                                    "author_association": p.get("authorAssociation"),
                                    "merged_by": ((p.get("mergedBy") or {}).get("login")),
                                    "created_at": p.get("createdAt"), "merged_at": p.get("mergedAt")}})
        elif ev.get("actor"):
            timeline.append({"type": "CLOSED", "at": ev.get("createdAt"),
                             "actor": ((ev.get("actor") or {}).get("login")),
                             "actor_type": ((ev.get("actor") or {}).get("__typename"))})
    return {
        "number": n.get("number"), "title": n.get("title"), "url": n.get("url"),
        "labels": [x.get("name") for x in (((n.get("labels") or {}).get("nodes")) or []) if x],
        "state_reason": n.get("stateReason"),
        "author": ((n.get("author") or {}).get("login")),
        "author_association": n.get("authorAssociation"),
        "created_at": n.get("createdAt"), "closed_at": n.get("closedAt"),
        "comments": comments, "timeline": timeline,
    }

def main():
    args = [a for a in sys.argv[1:] if "/" in a]
    if args:
        fulls = args
    else:
        data = json.load(open(os.path.join(HERE, "..", "data", "projects.json")))
        fulls = [p["full_name"] for p in data["projects"]]
    os.makedirs(OUTDIR, exist_ok=True)
    print(f"fetching closed (all) for {len(fulls)} repos...", flush=True)
    all_closed = res.closed_issue_batch(fulls)
    print("fetching closed (gfi-labelled)...", flush=True)
    gfi_closed = res.gfi_closed_batch(fulls)
    for full in fulls:
        fl = full.lower()
        gfi = gfi_closed.get(fl, [])
        chosen, scope = (gfi[:12], "good_first_issue_labelled") if len(gfi) >= 8 else (all_closed.get(fl, [])[:12], "all_closed_issues")
        chosen = sorted(chosen, key=lambda n: n.get("closedAt") or "", reverse=True)[:12]
        pack = {
            "repo": full, "generated_at": NOW, "sample_scope": scope,
            "sample_counts": {"gfi_labelled_closed_fetched": len(gfi), "all_closed_fetched": len(all_closed.get(fl, []))},
            "issues": [pack_issue(n) for n in chosen if n],
        }
        with open(os.path.join(OUTDIR, slug(full) + ".json"), "w") as f:
            json.dump(pack, f, indent=1, ensure_ascii=False)
        print(f"pack {full}: scope={scope} issues={len(pack['issues'])}", flush=True)
    print("ALL PACKS DONE", flush=True)

if __name__ == "__main__":
    main()
