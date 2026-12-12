# OSS Contribution Radar

**Repo:** [plutomichael/oss-contribution-radar](https://github.com/plutomichael/oss-contribution-radar)

A radar for finding large, actively maintained open-source
projects that are welcoming to first-time contributors. It surfaces beginner
issues, how to contribute, and measured newcomer experience (response and
merge times) for each project — so you can pick a first contribution with
evidence, not vibes.

## How it works: lightweight stack

- **Frontend:** Vite + React in [`frontend/`](frontend/) (`cd frontend &&
  npm install && npm run dev` — Vite dev server on port 5173, proxying
  `/api` to the Go backend on port 8080; `npm run build` produces the
  static build). The frontend loads data **API-first** via
  `GET /api/projects`, with a fallback to the static
  [`data/projects.json`](data/projects.json) so a static-only deployment
  (e.g. GitHub Pages) still works without the backend.
- **Backend:** Go in [`backend/`](backend/), stdlib `net/http` plus SQLite
  via `modernc.org/sqlite` (`cd backend && go run .` — `PORT` defaults to
  8080, `RADAR_DB` defaults to `../data/radar.db`, `RADAR_DATA` defaults to
  `../data/projects.json`).
- **Database:** SQLite at `data/radar.db`, seeded from
  `data/projects.json`. The database file is a local runtime artifact and
  is git-ignored (see [.gitignore](.gitignore)).
- **Data generation:** a Hermes agent periodically researches projects and
  commits the result to
  [`data/projects.json`](data/projects.json); `scripts/research.py` is the
  generator. The page itself is read-only — it never writes back to GitHub
  from your browser.

API endpoints (Go backend):

| Endpoint | Description |
|---|---|
| `GET /api/health` | Health check |
| `GET /api/projects?q&lang&difficulty&min_stars&sort` | List/search projects with filters |
| `GET /api/projects/{id}` | Single project by id |
| `POST /api/refresh` | Re-run `scripts/research.py` and re-seed the DB. Implemented in `backend/` and token-guarded: disabled (403) unless `RADAR_REFRESH_TOKEN` is set server-side; callers send it as `X-Refresh-Token` (see [Security](#security)) |

That keeps a static deployment cheap to host (the static frontend build
plus `data/projects.json` fallback works on GitHub Pages), easy to audit
(the generated data is plain JSON in git history), and free of API keys
in client code. The full filtered API requires the Go server.

## Discovery pipeline

### Inspired by GoodFirstIssue.dev — replicated, not logged into

[GoodFirstIssue.dev](https://goodfirstissue.dev) needs **no login**, and the
public site exposes only **repo-level** data (which repos have beginner
issues, grouped by language). There is no per-issue feed to scrape and no
account to reuse.

So this radar **replicates its generator idea directly against the GitHub
API** using plutomichael's GitHub PAT (see [Security](#security)):

> The agent does **not** log into GoodFirstIssue.dev, does not use anyone's
> GoodFirstIssue.dev session, and does not claim otherwise. GoodFirstIssue.dev
> is a design reference; GitHub is the data source.

### Two-step pattern: repo first, then its issues

1. **Find candidate repos** with the GitHub Search API, filtered by the
   star rule below.
2. **For each repo, count its open beginner issues** with a second,
   repo-scoped issue search, e.g.:

   ```
   repo:OWNER/REPO is:issue is:open label:"good first issue"
   ```

   This two-step split matters: repo discovery and issue counting are
   different searches with different qualifiers and rate limits, and issue
   search cannot do the repo-level star filtering in the same query.

### Gotcha: the `stars:` qualifier

In GitHub repository search, `stars:10000` means **exactly** 10,000 stars —
not "10,000 or more". To implement an "at least 10k stars" rule you must use
a range qualifier:

```
stars:>=10000
```

Using the bare number silently drops every repo above the threshold. (And
in issue search — step 2 — `stars:` is not a repo filter at all, which is
another reason the pipeline is two-step.)

### The 9 beginner labels

Issue counts are searched per repo for nine beginner/contribution labels:

1. `good first issue`
2. `help wanted`
3. `documentation`
4. `enhancement`
5. `bug`
6. `question`
7. `triage`
8. `tests`
9. `accessibility`

`good first issue`, `help wanted`, and `documentation` get first-class counts
in `data/projects.json` (`good_first_issue_count`, `help_wanted_count`, and
their `ways_to_contribute` entries); the rest are part of the label set the
generator pattern searches when classifying ways to contribute.

### The ≥10,000 stars rule

Only large, established projects are listed: a repo must have
**≥ 10,000 stars** (`stargazers_count >= 10000`) at research time.
`scripts/research.py` skips anything below that before doing any issue or
PR work, so small or brand-new repos never enter the radar by accident.

## How newcomer metrics are computed

For each project, `scripts/research.py` samples recent merged PRs and
computes newcomer experience from them. The method is recorded in every
record's `newcomer_stats.method` field in `data/projects.json`:

- **Sample:** the **newest 60 merged PRs** (by creation, via the GraphQL API:
  `pullRequests(states: MERGED, orderBy: CREATED_AT DESC)`) whose
  `mergedAt` is within the last **365 days**.
- **First-timer heuristic:** a sampled PR counts as a first-timer's if the
  author had **no earlier PR in that repo** before this PR's creation —
  checked in batches with aliased GraphQL search
  (`repo:… is:pr author:… created:<this PR's createdAt>`, `issueCount == 0`).
  It is a heuristic, not GitHub's official "first contribution" flag.
  (Note: `GET /repos/{repo}/pulls` has no `author` parameter — an earlier
  version of this script made that mistake and reported zero first-timers.)
- **First non-author response:** the earliest issue comment **or** PR review
  on that PR by anyone other than the PR author. Response time is
  `first_response − pr.created_at`, in hours.
- **Merge time:** `merged_at − pr.created_at`, reported as a median in days.
- **Small-sample guard:** if fewer than **5** first-timer merged PRs are in
  the sample (`first_time_merged_count < 5`), both medians are **`null`**
  and the record is marked `data_quality: "sparse"`. A median of one or two
  PRs would be noise dressed up as a statistic.

Each record also keeps up to 10 example first-timer PRs with their individual
response/merge times, so any number on the page can be traced back to real PRs.

## Running locally

Full stack (frontend + Go backend):

```bash
git clone https://github.com/plutomichael/oss-contribution-radar.git
cd oss-contribution-radar

# Backend (Go, port 8080 by default; seeds SQLite data/radar.db from
# data/projects.json; override with PORT / RADAR_DB / RADAR_DATA)
cd backend && go run .

# Frontend (Vite dev server on port 5173, proxies /api to :8080)
cd ../frontend && npm install && npm run dev
# then open http://localhost:5173/
```

Static-only (no backend — the frontend build falls back to
`data/projects.json`):

```bash
cd frontend && npm install && npm run build
python3 -m http.server 8000   # serve the built output / repo over HTTP
# then open http://localhost:8000/
```

(`file://` will not work for `fetch` — always serve over HTTP.)

Docker: the repo-root `Dockerfile` is a multi-stage build (`node:alpine`
frontend build + `golang:alpine` backend build + `alpine` runtime,
serving on port 8080):

```bash
docker build -t oss-contribution-radar .
docker run -p 8080:8080 oss-contribution-radar
```

## Deploying to GitHub Pages

GitHub Pages serves the **static frontend build only**, with the
`data/projects.json` fallback — there is no Go backend on Pages, so the
full `/api` surface (filtering/search server-side, `/api/health`, refresh)
needs the Go server deployed separately. Build the frontend and publish
its output:

```bash
cd frontend && npm install && npm run build
```

Via the web UI (classic branch deploy): repo → **Settings → Pages** →
"Deploy from a branch" → branch **`main`**, folder serving the built
frontend output. Via the API (equivalent, for a Pages site pointed at
`main`):

```bash
# Create/point the Pages site at main:/ — requires a token with Pages admin
curl -X POST \
  -H "Authorization: Bearer ***" \
  -H "Accept: application/vnd.github+json" \
  https://api.github.com/repos/plutomichael/oss-contribution-radar/pages \
  -d '{"source":{"branch":"main","path":"/"}}'
# Use PUT …/pages instead if a Pages site already exists.
```

## How the agent refreshes data

1. Set the GitHub token in the environment (never in a file in this repo):

   ```bash
   export PAT_GITHUB=…   # plutomichael's PAT; read from env only, never printed
   ```

2. Run the research script — it reads `PAT_GITHUB`, queries the GitHub API,
   applies the ≥10k-stars rule, computes the metrics above, and rewrites
   `data/projects.json`:

   ```bash
   python3 scripts/research.py
   ```

3. Review the diff and commit the regenerated data:

   ```bash
   git diff data/projects.json
   git add data/projects.json
   git commit -m "data: refresh projects.json"
   git push
   ```

GitHub Pages then redeploys automatically from `main`. The script paces
Search API calls (≈2.2s apart; Search is limited to 30/min) and backs off on
403/429, so a refresh run is slow by design rather than rate-limit-banned.

The Go backend seeds its SQLite database (`data/radar.db`) from
`data/projects.json`, so a data refresh reaches the API by regenerating
that JSON (and letting the backend re-seed). The backend also implements
`POST /api/refresh`: token-guarded by `RADAR_REFRESH_TOKEN` /
`X-Refresh-Token` (disabled with 403 when the env token is unset), it
re-runs `scripts/research.py` and re-seeds the DB.

## Security

- **Never commit a token.** `PAT_GITHUB` lives only in the agent's
  environment. `.gitignore` excludes env files, secret files, and local
  caches; if a token ever appears in a commit, treat it as compromised,
  revoke/rotate it on GitHub, and rewrite history — do not just delete the
  line in a follow-up commit.
- **The PAT is an API credential, not a browser login.** It is sent only as
  an `Authorization: Bearer …` header to `api.github.com`. It is never typed
  into a website, never used to log into GoodFirstIssue.dev (which needs no
  login anyway), and never printed by the research script.
- **Third-party sign-ups are the account owner's job.** If you want a
  CodeTriage (or similar) account, sign up yourself, in your own browser,
  with your own credentials. **Never** share a password, a 2FA/TOTP code, an
  OAuth authorization code, or a session cookie with the agent or in this
  repo — there is no legitimate workflow that needs them.
- Keep the PAT scoped to the minimum (public-repo read access for API
  search is enough for the research script) and rotate it on a schedule.
- **Backend refresh token:** `POST /api/refresh` is guarded by a
  server-side token from the environment (`RADAR_REFRESH_TOKEN`, sent by
  callers as `X-Refresh-Token`); with the env var unset the endpoint is
  disabled (403). Never hard-code the token, put it in frontend code, or
  commit it.
- **Local artifacts stay local:** `.gitignore` excludes `.env`,
  `__pycache__/`, `.venv/`, `node_modules/`, `frontend/dist/`, and the
  SQLite database (`*.db*` — `data/radar.db` and its journal/WAL/SHM
  sidecars). Never commit the database or a built `frontend/dist/`.

## Contributing to this radar itself

Contributions to the radar (as opposed to the OSS projects it lists) are
welcome via pull request:

- **Add/remove a tracked project:** edit the `REPOS` list in
  [`scripts/research.py`](scripts/research.py) (the repo must meet the
  ≥10,000-star rule), run the script with `PAT_GITHUB` set, and commit the
  regenerated `data/projects.json` — don't hand-edit the JSON without
  re-running the generator, or the per-record `method`/`computed_at` fields
  will lie.
- **Fix metrics or discovery:** change `scripts/research.py`, keep the
  documented method in `newcomer_stats.method` in sync with the code, and
  note the change in your PR description.
- **Fix the page:** the frontend is Vite + React in `frontend/` — test
  with `cd frontend && npm install && npm run dev` (and `npm run build`)
  before opening the PR; keep the API-first load with the static
  `data/projects.json` fallback intact.
- **Fix the backend:** Go in `backend/` (`cd backend && go run .`); keep
  `PORT`/`RADAR_DB`/`RADAR_DATA` env handling and the endpoint shapes in
  sync with this README, and keep `POST /api/refresh` token-guarded
  (`RADAR_REFRESH_TOKEN` / `X-Refresh-Token`, disabled when unset).
- **Never commit secrets:** no tokens, `.env` files, or cookie/session dumps
  anywhere in the tree (see [.gitignore](.gitignore) and
  [Security](#security)).

## Repository layout

```
frontend/             Vite + React app (API-first; static data/projects.json fallback)
backend/              Go backend (stdlib net/http + SQLite via modernc.org/sqlite)
data/projects.json    Generated project data — do not hand-edit; re-run the script
data/radar.db         SQLite database seeded from projects.json (local; git-ignored)
scripts/research.py   Research/metrics generator (reads PAT_GITHUB from env)
Dockerfile            Multi-stage build (node:alpine + golang:alpine + alpine runtime)
README.md             This file
.gitignore            Env, secrets, caches, dependencies, build output, DB files
```
