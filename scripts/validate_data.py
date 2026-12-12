#!/usr/bin/env python3
"""Validate data/projects.json for oss-contribution-radar (stdlib only).

Usage: python3 scripts/validate_data.py [path]
Default path: data/projects.json (relative to cwd, falling back to
the repo root relative to this script).
Prints PASS/FAIL per check; exits 1 on any failure.
"""
import json
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import unquote_plus, urlparse

results = []  # (ok, label, detail)


def check(ok, label, detail=""):
    results.append((bool(ok), label, detail))
    suffix = f" ({detail})" if detail else ""
    print(f"{'PASS' if ok else 'FAIL'}: {label}{suffix}")
    return bool(ok)


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def is_number(v):
    return (isinstance(v, (int, float)) and not isinstance(v, bool))


def parse_iso(v):
    """Return True if v is an ISO-8601 date/datetime string."""
    if not isinstance(v, str) or not v.strip():
        return False
    s = v.strip()
    try:
        date.fromisoformat(s)
        return True
    except ValueError:
        pass
    try:
        datetime.fromisoformat(s.replace("Z", "+00:00") if s.endswith("Z") else s)
        return True
    except ValueError:
        return False


def check_iso(value, label, required=True):
    if value is None:
        if required:
            return check(False, label, "missing/null, expected ISO date/datetime")
        return check(True, label, "null (allowed)")
    return check(parse_iso(value), label, f"got {value!r}")


def check_count(value, label, required=True, allow_none=False):
    if value is None:
        if allow_none:
            return check(True, label, "null (allowed)")
        return check(False, label, "missing/null, expected count >= 0")
    ok = is_int(value) and value >= 0
    # tolerate integral floats? counts in this dataset are ints; reject others
    return check(ok, label, f"got {value!r}")


def check_https(value, label, host=None):
    if not isinstance(value, str) or not value:
        return check(False, label, f"got {value!r}, expected https URL")
    p = urlparse(value)
    ok = p.scheme == "https" and bool(p.netloc)
    if host:
        ok = ok and p.netloc == host
    return check(ok, label, f"got {value!r}" + (f", expected host {host}" if host else ""))


def validate(data):
    # ---- Envelope ----
    if not isinstance(data, dict):
        check(False, "envelope is an object", f"got {type(data).__name__}")
        return
    check(True, "envelope is an object")
    check(data.get("schema_version") == 1, "envelope schema_version == 1",
          f"got {data.get('schema_version')!r}")
    check_iso(data.get("generated_at"), "envelope generated_at is ISO")

    projects = data.get("projects")
    if not isinstance(projects, list):
        check(False, "envelope projects is a list", f"got {type(projects).__name__}")
        return
    check(True, "envelope projects is a list", f"{len(projects)} project(s)")

    # ---- Unique ids ----
    ids = []
    for i, p in enumerate(projects):
        if isinstance(p, dict) and isinstance(p.get("id"), str) and p.get("id"):
            ids.append(p["id"])
        else:
            check(False, f"projects[{i}].id present (non-empty string)",
                  f"got {p.get('id')!r}" if isinstance(p, dict) else f"project is {type(p).__name__}")
    seen, dupes = set(), set()
    for pid in ids:
        if pid in seen:
            dupes.add(pid)
        seen.add(pid)
    check(not dupes, "project ids unique",
          f"duplicates: {sorted(dupes)}" if dupes else f"{len(ids)} unique id(s)")

    # ---- Per-project ----
    for i, p in enumerate(projects):
        pref = f"projects[{i}]"
        if not isinstance(p, dict):
            check(False, f"{pref} is an object", f"got {type(p).__name__}")
            continue
        pid = p.get("id") or p.get("full_name") or f"index {i}"
        pref = f"projects[{i}] ({pid})"

        # stars >= 10000
        stars = p.get("stars")
        check(is_int(stars) and stars >= 10000, f"{pref} stars >= 10000", f"got {stars!r}")

        # repo_url https github.com
        check_https(p.get("repo_url"), f"{pref} repo_url https://github.com", host="github.com")

        # counts >= 0
        check_count(p.get("forks"), f"{pref} forks >= 0")
        check_count(p.get("open_issues"), f"{pref} open_issues >= 0")
        check_count(p.get("good_first_issue_count"), f"{pref} good_first_issue_count >= 0")
        check_count(p.get("help_wanted_count"), f"{pref} help_wanted_count >= 0", required=False, allow_none=True)

        # dates ISO (if present, must parse; last_researched_at/last_push_at expected)
        if "last_push_at" in p:
            check_iso(p.get("last_push_at"), f"{pref} last_push_at is ISO", required=False)
        if "last_researched_at" in p:
            check_iso(p.get("last_researched_at"), f"{pref} last_researched_at is ISO", required=False)
        source = p.get("source") or {}
        if isinstance(source, dict):
            if "github_updated_at" in source:
                check_iso(source.get("github_updated_at"), f"{pref} source.github_updated_at is ISO", required=False)
            if "analyzed_at" in source:
                check_iso(source.get("analyzed_at"), f"{pref} source.analyzed_at is ISO", required=False)

        # difficulty 1-3 or null with reason required
        diff = p.get("difficulty", None)
        if diff is None:
            reason = p.get("difficulty_reason")
            ok = isinstance(reason, str) and bool(reason.strip())
            check(ok, f"{pref} difficulty null requires difficulty_reason",
                  f"difficulty_reason={reason!r}")
        else:
            check(is_int(diff) and 1 <= diff <= 3, f"{pref} difficulty in 1..3 or null",
                  f"got {diff!r}")

        # newcomer_stats: medians null when first_time_merged_count < 5; counts; dates; examples
        stats = p.get("newcomer_stats")
        if stats is not None:
            if not isinstance(stats, dict):
                check(False, f"{pref} newcomer_stats is an object", f"got {type(stats).__name__}")
            else:
                ft = stats.get("first_time_merged_count")
                check_count(ft, f"{pref} newcomer_stats.first_time_merged_count >= 0")
                check_count(stats.get("sample_size"), f"{pref} newcomer_stats.sample_size >= 0",
                            required=False, allow_none=True)
                check_count(stats.get("sample_window_days"), f"{pref} newcomer_stats.sample_window_days >= 0",
                            required=False, allow_none=True)
                if is_int(ft) and ft < 5:
                    for med in ("median_hours_first_response", "median_days_to_merge"):
                        v = stats.get(med)
                        check(v is None, f"{pref} newcomer_stats.{med} null when first_time_merged_count < 5",
                              f"first_time_merged_count={ft}, {med}={v!r}")
                else:
                    for med in ("median_hours_first_response", "median_days_to_merge"):
                        v = stats.get(med)
                        if v is not None:
                            check(is_number(v) and v >= 0, f"{pref} newcomer_stats.{med} >= 0 if present",
                                  f"got {v!r}")
                        else:
                            check(True, f"{pref} newcomer_stats.{med} >= 0 if present", "null (allowed)")
                if "computed_at" in stats:
                    check_iso(stats.get("computed_at"), f"{pref} newcomer_stats.computed_at is ISO", required=False)
                examples = stats.get("examples")
                if examples is not None:
                    if not isinstance(examples, list):
                        check(False, f"{pref} newcomer_stats.examples is a list", f"got {type(examples).__name__}")
                    else:
                        for j, ex in enumerate(examples):
                            epref = f"{pref} newcomer_stats.examples[{j}]"
                            if not isinstance(ex, dict):
                                check(False, f"{epref} is an object", f"got {type(ex).__name__}")
                                continue
                            check_https(ex.get("url"), f"{epref} url https")
                            if "merged_at" in ex and ex.get("merged_at") is not None:
                                check_iso(ex.get("merged_at"), f"{epref} merged_at is ISO", required=False)
                            if "number" in ex:
                                n = ex.get("number")
                                check(is_int(n) and n > 0, f"{epref} number > 0", f"got {n!r}")
                            for tf in ("time_to_first_response_hours", "time_to_merge_hours"):
                                if tf in ex and ex.get(tf) is not None:
                                    v = ex.get(tf)
                                    check(is_number(v) and v >= 0, f"{epref} {tf} >= 0", f"got {v!r}")

        # ways_to_contribute: search_url https and encodes labels
        ways = p.get("ways_to_contribute")
        if ways is not None:
            if not isinstance(ways, list):
                check(False, f"{pref} ways_to_contribute is a list", f"got {type(ways).__name__}")
            else:
                for j, w in enumerate(ways):
                    wpref = f"{pref} ways_to_contribute[{j}]"
                    if not isinstance(w, dict):
                        check(False, f"{wpref} is an object", f"got {type(w).__name__}")
                        continue
                    url = w.get("search_url")
                    check_https(url, f"{wpref} search_url https")
                    labels = w.get("labels") or []
                    if labels and isinstance(url, str):
                        decoded = unquote_plus(url)
                        for lab in labels:
                            check(str(lab) in decoded, f"{wpref} search_url encodes label {lab!r}",
                                  f"decoded contains label: {str(lab) in decoded}")
                    if "open_count" in w:
                        check_count(w.get("open_count"), f"{wpref} open_count >= 0", allow_none=True)
                    if "difficulty" in w and w.get("difficulty") is not None:
                        d = w.get("difficulty")
                        check(is_int(d) and 1 <= d <= 3, f"{wpref} difficulty in 1..3", f"got {d!r}")
                    elif "difficulty" in w and w.get("difficulty") is None:
                        # ways have no reason field in schema; null difficulty on a way
                        # is only acceptable with a reason/description present
                        reason = w.get("difficulty_reason") or w.get("description")
                        ok = isinstance(reason, str) and bool(reason.strip())
                        check(ok, f"{wpref} difficulty null requires reason/description",
                              f"got {reason!r}")


def default_path():
    cwd_default = Path("data/projects.json")
    if cwd_default.exists():
        return cwd_default
    script_default = Path(__file__).resolve().parent.parent / "data" / "projects.json"
    return script_default if script_default.exists() else cwd_default


def main(argv):
    path = Path(argv[1]) if len(argv) > 1 else default_path()
    print(f"Validating {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        check(False, "file readable", str(e))
        print(f"\n{sum(1 for ok, _, _ in results if ok)} passed, {sum(1 for ok, _, _ in results if not ok)} failed")
        return 1
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        check(False, "file is valid JSON", str(e))
        print(f"\n{sum(1 for ok, _, _ in results if ok)} passed, {sum(1 for ok, _, _ in results if not ok)} failed")
        return 1
    check(True, "file is valid JSON")
    validate(data)
    passed = sum(1 for ok, _, _ in results if ok)
    failed = len(results) - passed
    print(f"\n{passed} passed, {failed} failed")
    print("RESULT: " + ("PASS" if failed == 0 else "FAIL"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
