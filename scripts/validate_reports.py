#!/usr/bin/env python3
"""Validate qualitative take reports against their evidence packs (anti-hallucination).

For each reports/<slug>.json: every quoted string (successful/failed claims)
must appear (whitespace-normalized) in the corresponding pack's comment bodies;
every cited issue/pr number must exist in the pack. Schema sanity + narrative
length. Exit 1 on any failure. Usage: python3 scripts/validate_reports.py [slug ...]
"""
import json, os, re, sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
PACKS = os.path.join(ROOT, "reports", "packs")
REPORTS = os.path.join(ROOT, "reports")

def norm(s):
    return re.sub(r"\s+", " ", (s or "")).strip().lower()

def main():
    slugs = sys.argv[1:]
    if not slugs:
        slugs = sorted(f[:-5] for f in os.listdir(REPORTS)
                       if f.endswith(".json") and os.path.exists(os.path.join(PACKS, f)))
    total_fail = 0
    for slug in slugs:
        tpath = os.path.join(REPORTS, slug + ".json")
        ppath = os.path.join(PACKS, slug + ".json")
        errs = []
        if not os.path.exists(tpath):
            print(f"FAIL {slug}: report missing"); total_fail += 1; continue
        if not os.path.exists(ppath):
            print(f"FAIL {slug}: pack missing"); total_fail += 1; continue
        rep = json.load(open(tpath)); pack = json.load(open(ppath))
        bodies = [norm(c.get("body")) for iss in pack["issues"] for c in iss["comments"]]
        joined = "\n".join(bodies)
        issue_nums = {iss["number"] for iss in pack["issues"]}
        pr_nums = {ev["pr"]["number"] for iss in pack["issues"] for ev in iss["timeline"]
                   if ev.get("type") == "CROSS_REF_PR" and ev.get("pr")}
        if not (rep.get("narrative") and len(rep["narrative"]) >= 200):
            errs.append("narrative missing/too short (<200 chars)")
        if rep.get("repo") != pack.get("repo"):
            errs.append(f"repo mismatch report={rep.get('repo')} pack={pack.get('repo')}")
        if set(rep.get("sampled_issue_numbers") or []) - issue_nums:
            errs.append(f"sampled issues not in pack: {set(rep.get('sampled_issue_numbers') or []) - issue_nums}")
        for kind in ("successful_claims", "failed_claims"):
            for q in rep.get(kind) or []:
                quote = norm(q.get("quote"))
                # pack bodies may be truncated at 350 chars; accept prefix matches
                if quote and quote[:120] not in joined:
                    errs.append(f"{kind} quote not in pack (author={q.get('author_login')}, issue={q.get('issue_number')}): {quote[:80]!r}")
                if q.get("issue_number") not in issue_nums:
                    errs.append(f"{kind} issue not in pack: {q.get('issue_number')}")
                if q.get("pr_number") is not None and q.get("pr_number") not in pr_nums:
                    errs.append(f"{kind} pr not in pack: {q.get('pr_number')}")
        steps = rep.get("steps") or []
        if not (2 <= len(steps) <= 7):
            errs.append(f"steps count {len(steps)} not in 2..7")
        if rep.get("confidence") not in ("high", "medium", "low"):
            errs.append(f"bad confidence: {rep.get('confidence')}")
        if errs:
            total_fail += 1
            print(f"FAIL {slug}:")
            for e in errs: print("  -", e)
        else:
            print(f"PASS {slug}: narrative={len(rep['narrative'])}ch claims={len(rep.get('successful_claims') or [])}/{len(rep.get('failed_claims') or [])} steps={len(steps)}")
    print(f"reports checked: {len(slugs)}, failed: {total_fail}")
    sys.exit(1 if total_fail else 0)

if __name__ == "__main__":
    main()
