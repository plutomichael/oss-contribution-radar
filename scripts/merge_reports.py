#!/usr/bin/env python3
"""Merge qualitative per-repo reports (reports/*.json, schema v4) into
data/projects.json as p.issue_take_report. Idempotent; run after reports exist."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
data_path = ROOT / 'data' / 'projects.json'
env = json.loads(data_path.read_text())
projects = env['projects']

# fix >160-char quotes in source reports by truncating to a verbatim prefix
reports = {}
for f in sorted((ROOT / 'reports').glob('*.json')):
    d = json.loads(f.read_text())
    changed = False
    for kind in ('successful_claims', 'failed_claims'):
        for c in d.get(kind) or []:
            q = c.get('quote') or ''
            if len(q) > 160:
                cut = q[:160]
                sp = cut.rfind(' ')
                c['quote'] = cut[:sp].rstrip() if sp > 80 else cut
                changed = True
    if changed:
        f.write_text(json.dumps(d, ensure_ascii=False, indent=1) + '\n')
    reports[d['repo'].lower()] = d

missing = []
n = 0
for p in projects:
    rep = reports.get(p['full_name'].lower())
    if rep:
        p['issue_take_report'] = rep
        n += 1
    else:
        p.pop('issue_take_report', None)
        missing.append(p['full_name'])

data_path.write_text(json.dumps(env, ensure_ascii=False, indent=1) + '\n')
print(f'merged {n}/{len(projects)} reports; missing={missing}')
