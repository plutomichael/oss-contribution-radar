#!/usr/bin/env python3
"""Tag projects whose owner organization participated in Google Summer of Code.

Source of truth: the official GSoC archive API
  GET https://summerofcode.withgoogle.com/api/archive/programs/{year}/organizations/
for years 2023-2026. OWNER_TO_SLUG below is a *verified* mapping only: every
entry was confirmed against the org's archive record (slug/name/website match
and, for umbrellas, the org detail record naming the project/owner, e.g.
CNCF ideas listing Kubernetes + Jaeger, ASF listing apache/* projects).
Passing mentions (Helm/Argo under CNCF, torvalds/linux under the Linux
Foundation, scikit-learn/numpy/pandas under NumFOCUS) were deliberately
excluded. Run after scripts/research.py / scripts/merge_reports.py.
Writes p['gsoc'] = {org, slug, years, url} into data/projects.json.
"""
import json, os, sys, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "data", "projects.json")
YEARS = [2023, 2024, 2025, 2026]
API = "https://summerofcode.withgoogle.com/api/archive/programs/{}/organizations/"
BASE = "https://summerofcode.withgoogle.com/programs/{}/organizations/{}"

# GitHub owner (lowercase) -> official GSoC org slug. Verified 2026-12-15
# against archive records (see header). Umbrella orgs tag every repo in the
# dataset under that owner (e.g. apache-originated repos via ASF).
OWNER_TO_SLUG = {
    "apache": "apache-software-foundation",
    "django": "django-software-foundation-8o",
    "electron": "electron",
    "google-gemini": "gemini-cli",
    "jax-ml": "jax-and-keras",
    "keras-team": "jax-and-keras",
    "jina-ai": "jina-ai-sb",
    "julialang": "the-julia-language",
    "neovim": "neovim",
    "opencv": "opencv",
    "rust-lang": "the-rust-foundation",
    "tensorflow": "tensorflow-d1",
    "wagtail": "wagtail",
    "zulip": "zulip",
    "python": "python-software-foundation",
    "laurent22": "joplin",
    "jaegertracing": "cncf",
    "kubernetes": "cncf",
}


def fetch_orgs():
    slug_years, slug_name = {}, {}
    for y in YEARS:
        req = urllib.request.Request(API.format(y), headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.load(r)
        for o in data:
            slug_years.setdefault(o["slug"], []).append(y)
            slug_name[o["slug"]] = o["name"]
    return slug_years, slug_name


def main():
    slug_years, slug_name = fetch_orgs()
    missing = [s for s in set(OWNER_TO_SLUG.values()) if s not in slug_years]
    if missing:
        sys.exit(f"FAIL: mapped GSoC slugs not found in archive: {missing}")
    with open(OUT) as f:
        env = json.load(f)
    tagged = []
    for p in env["projects"]:
        owner = (p.get("full_name") or "").split("/")[0].lower()
        p.pop("gsoc", None)
        slug = OWNER_TO_SLUG.get(owner)
        if slug:
            years = sorted(slug_years[slug])
            p["gsoc"] = {
                "org": slug_name[slug],
                "slug": slug,
                "years": years,
                "url": BASE.format(years[-1], slug),
            }
            tagged.append((p["full_name"], slug_name[slug], years))
    with open(OUT, "w") as f:
        json.dump(env, f, indent=1, ensure_ascii=False)
        f.write("\n")
    print(f"tagged {len(tagged)} projects:")
    for name, org, years in tagged:
        print(f"  {name} <- {org} {years}")


if __name__ == "__main__":
    main()
