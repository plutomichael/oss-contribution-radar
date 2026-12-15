import { useEffect, useMemo, useState } from 'react';
import { fetchProjects } from './api.js';

/* OSS Contribution Radar — Vite + React (plain JSX, hash routing, no router/state libs).
   Data envelope (scripts/research.py): {schema_version, generated_at, projects:[{
   id,name,full_name,owner,repo_url,description,primary_language,languages,topics,license,stars,
   forks,open_issues,last_push_at,archived,homepage_url,good_first_issue_count,help_wanted_count,
   labels,difficulty,difficulty_reason,data_quality,contributing:{guide_url,steps,prerequisites,
   gotchas,summary},requires_cla,newcomer_stats:{sample_size,sample_window_days,
   first_time_merged_count,median_hours_first_response,median_days_to_merge,computed_at,method,
   examples:[{number,title,url,author_login,merged_at,time_to_first_response_hours,time_to_merge_hours}]},
   ways_to_contribute:[{type,title,description,labels,open_count,search_url,difficulty}],source,last_researched_at}]} */

const INSUFFICIENT = '— insufficient data';
const SORTS = [
  ['best', 'Best match'], ['fastest-response', 'Fastest response'], ['fastest-merge', 'Fastest merge'],
  ['stars', 'Most stars'], ['recent', 'Most recent'], ['gfi', 'Most good-first'], ['name', 'Name A–Z'],
];
const isNum = (v) => typeof v === 'number' && Number.isFinite(v);
const fmtInt = (v) => (isNum(v) ? new Intl.NumberFormat().format(v) : INSUFFICIENT);
const fmtHours = (v) => (!isNum(v) ? INSUFFICIENT : v < 48 ? `${v}h` : `${(v / 24).toFixed(1)}d`);
const fmtDays = (v) => (!isNum(v) ? INSUFFICIENT : `${v}d`);
const fmtDate = (v) => {
  if (!v) return INSUFFICIENT;
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
};
const difficultyText = (d) => ({ 1: '1 · Gentle ramp', 2: '2 · Moderate', 3: '3 · Steep' }[d] || (isNum(d) ? String(d) : INSUFFICIENT));
const gsocYears = (p) => (p?.gsoc && Array.isArray(p.gsoc.years) ? p.gsoc.years.filter((y) => Number.isFinite(y)) : []);
const gsocTagText = (p) => { const y = gsocYears(p); return y.length ? `GSoC ’${String(y[y.length - 1]).slice(2)}` : 'GSoC'; };
const gsocTitle = (p) => (p?.gsoc ? `${p.gsoc.org || 'Google Summer of Code'} — accepted org in ${gsocYears(p).join(', ') || 'GSoC'}` : 'Google Summer of Code');
const projectLanguages = (p) => {
  const set = new Set();
  if (p.primary_language) set.add(p.primary_language);
  (Array.isArray(p.languages) ? p.languages : []).forEach((l) => {
    if (l) set.add(typeof l === 'string' ? l : l.name || '');
  });
  return [...set].filter(Boolean);
};
function Insufficient() { return <span className="insufficient">{INSUFFICIENT}</span>; }
function Metric({ value, format }) { return isNum(value) ? format(value) : <Insufficient />; }
function routeId() {
  const m = window.location.hash.match(/^#\/project\/(.+)$/);
  return m ? decodeURIComponent(m[1]) : null;
}
function initialFilters() {
  const p = new URLSearchParams(window.location.search);
  const ms = parseInt(p.get('minStars'), 10);
  return {
    q: p.get('q') || '',
    langs: new Set((p.get('lang') || '').split(',').map((s) => s.trim()).filter(Boolean)),
    diff: ['1', '2', '3'].includes(p.get('diff')) ? p.get('diff') : '',
    minStars: Number.isFinite(ms) ? Math.max(10000, ms) : 10000,
    sort: SORTS.some(([v]) => v === p.get('sort')) ? p.get('sort') : 'best',
    resp: ['24h', '1wk'].includes(p.get('resp')) ? p.get('resp') : '',
    merge: ['1wk', '1mo'].includes(p.get('merge')) ? p.get('merge') : '',
    gfi: p.get('gfi') === '1',
    gsoc: p.get('gsoc') === '1',
    guide: p.get('guide') === '1',
    notArchived: p.get('notArchived') === '1',
  };
}
function searchScore(p, q) {
  if (!q) return 0;
  const hay = {
    name: (p.name || '').toLowerCase(), full: (p.full_name || '').toLowerCase(),
    owner: (p.owner || '').toLowerCase(), desc: (p.description || '').toLowerCase(),
    topics: (p.topics || []).join(' ').toLowerCase(), lang: projectLanguages(p).join(' ').toLowerCase(),
    gsoc: p.gsoc ? 'gsoc google summer of code' : '',
  };
  let s = 0;
  q.toLowerCase().split(/\s+/).filter(Boolean).forEach((t) => {
    if (hay.name.includes(t)) s += 8;
    if (hay.full.includes(t)) s += 6;
    if (hay.owner.includes(t)) s += 4;
    if (hay.lang.includes(t)) s += 4;
    if (hay.gsoc && hay.gsoc.includes(t)) s += 3;
    if (hay.topics.includes(t)) s += 3;
    if (hay.desc.includes(t)) s += 2;
  });
  return s;
}
const byNumAscNullLast = (a, b) => (isNum(a) && isNum(b) ? a - b : isNum(a) ? -1 : isNum(b) ? 1 : 0);

function ProjectCard({ p }) {
  const st = p.newcomer_stats || {};
  const c = p.contributing || {};
  const href = `#/project/${encodeURIComponent(p.id || '')}`;
  return (
    <article className="card">
      <div>
        <span className="owner">{p.owner || ''}{p.full_name ? ` · ${p.full_name}` : ''}</span>
        <h2><a href={href}>{p.name || p.full_name || p.id || 'Unnamed project'}</a></h2>
      </div>
      <p className="desc">{p.description || <Insufficient />}</p>
      <div className="tags">
        <span className="tag">★ {fmtInt(p.stars)}</span>
        <span className="tag difficulty">Difficulty {difficultyText(p.difficulty)}</span>
        {p.gsoc ? <a className="tag gsoc" href={p.gsoc.url || undefined} target="_blank" rel="noopener noreferrer" title={gsocTitle(p)}>{gsocTagText(p)}</a> : null}
        {p.archived ? <span className="tag warn">Archived</span> : null}
        {isNum(p.good_first_issue_count) && p.good_first_issue_count > 0
          ? <span className="tag good">{fmtInt(p.good_first_issue_count)} good-first-issues</span> : null}
        {c.guide_url ? <span className="tag good">Has guide</span> : null}
        {p.data_quality ? <span className="tag">Data: {p.data_quality}</span> : null}
      </div>
      <div className="stats" aria-label={`Newcomer responsiveness for ${p.full_name || p.name || ''}`}>
        <div className="stat"><b><Metric value={st.median_hours_first_response} format={fmtHours} /></b><span>1st response</span></div>
        <div className="stat"><b><Metric value={st.median_days_to_merge} format={fmtDays} /></b><span>To merge</span></div>
        <div className="stat"><b>{isNum(p.good_first_issue_count) ? fmtInt(p.good_first_issue_count) : <Insufficient />}</b><span>Good 1st issues</span></div>
      </div>
      <div className="tags">
        {projectLanguages(p).map((l) => <span className="tag" key={`l-${l}`}>{l}</span>)}
        {(Array.isArray(p.topics) ? p.topics.slice(0, 5) : []).map((t) => <span className="tag" key={`t-${t}`}>#{t}</span>)}
        {p.license ? <span className="tag">{p.license}</span> : null}
        <span className="tag">Pushed {fmtDate(p.last_push_at)}</span>
      </div>
      {p.difficulty_reason ? <p className="desc small">{p.difficulty_reason}</p> : null}
      <footer>
        <a className="btn primary" href={href} aria-label={`View details for ${p.full_name || p.name || ''}`}>View details ›</a>
        {p.repo_url ? <a href={p.repo_url} target="_blank" rel="noopener noreferrer">GitHub ↗</a> : null}
      </footer>
    </article>
  );
}

function ClaBadge({ value }) {
  if (value === true) return <span className="badge unknown">Yes — CLA / DCO required</span>;
  if (value === false) return <span className="badge ok">No CLA detected</span>;
  return <><span className="badge unknown">Unknown</span> <Insufficient /></>;
}
function ListOrInsufficient({ items }) {
  if (!Array.isArray(items) || !items.length) return <p className="insufficient">{INSUFFICIENT} — none recorded.</p>;
  return <ul className="plain">{items.map((x, i) => <li key={i}>{typeof x === 'string' ? x : (x && x.name) || JSON.stringify(x)}</li>)}</ul>;
}
function sourceRows(p) {
  if (p.source == null) return [['Source', INSUFFICIENT]];
  if (typeof p.source === 'string') return [['Source', p.source]];
  return Object.entries(p.source).map(([k, v]) => [k, v == null ? INSUFFICIENT : String(v)]);
}

function TakeHowBadge({ e }) {
  const how = e?.how;
  if (how === 'maintainer_assigned') return <span className="badge">Assigned by maintainer</span>;
  if (how === 'self_assigned') return <span className="badge">Self-assigned</span>;
  if (how === 'claimed_comment' || e?.claimed_before_pr === true) return <span className="badge ok">Claimed first</span>;
  if (how === 'direct_pr' || e?.claimed_before_pr === false) return <span className="badge">Direct PR</span>;
  return <span className="badge unknown">Unknown</span>;
}
const ratioText = (a, b) => (isNum(a) && isNum(b) ? `${a} / ${b}` : null);
const countText = (v) => (isNum(v) ? String(v) : '—');

/* Rich-text narrative: break the single-paragraph evidence text into readable
   paragraphs at sentence boundaries, emphasize quoted evidence inline. */
function narrativeParagraphs(text) {
  const clean = String(text || '').trim();
  if (!clean) return [];
  const blocks = clean.split(/\n\s*\n/).map((s) => s.trim()).filter(Boolean);
  const paras = [];
  for (const block of blocks) {
    if (block.length <= 420) { paras.push(block); continue; }
    const sentences = block.match(/[^.!?]+[.!?]+["')\]]*\s*(?=$|\s+[A-Z0-9"“(\[])/g)
      || block.match(/[^.!?]+[.!?]+["')\]]*\s*/g) || [block];
    if (sentences.join('').length < block.length * 0.9) { paras.push(block); continue; }
    let cur = '';
    for (const s of sentences) {
      if (cur && cur.trim().length + s.length > 360) { paras.push(cur.trim()); cur = s; }
      else cur += s;
    }
    if (cur.trim()) paras.push(cur.trim());
  }
  return paras;
}
function renderRichText(para) {
  const parts = String(para).split(/("[^"]{8,}"|“[^”]{8,}”|(?<=^|[\s(“])'[^']{10,}?'(?=[\s.,;:!?)]|$))/g).filter(Boolean);
  return parts.map((part, i) => (part.startsWith('"') || part.startsWith('“') || part.startsWith("'")
    ? <span key={i} className="take-quote">{part}</span> : <span key={i}>{part}</span>));
}

function Detail({ p, envelope }) {
  const st = p.newcomer_stats || {};
  const flow = p.issue_to_pr_flow || {};
  const takeSteps = Array.isArray(flow.steps_take_issue) && flow.steps_take_issue.length ? flow.steps_take_issue
    : Array.isArray(flow.steps_issue_to_pr) && flow.steps_issue_to_pr.length ? flow.steps_issue_to_pr : [];
  const takeExamples = Array.isArray(flow.examples) ? flow.examples : [];
  const scopeText = flow.sample_scope === 'good_first_issue_labelled' ? 'good-first-issue labelled closed issues'
    : flow.sample_scope === 'all_closed_issues' ? 'all closed issues' : 'Measured from recent closed issues';
  const successfulClaims = Array.isArray(flow.successful_claims) ? flow.successful_claims.filter(Boolean) : [];
  const failedClaims = Array.isArray(flow.failed_claims) ? flow.failed_claims.filter(Boolean) : [];
  // v4 qualitative report (per-project, may be absent — v3 flow rendering below is the fallback)
  const report = p.issue_take_report && typeof p.issue_take_report === 'object' ? p.issue_take_report : null;
  const isV4 = !!report;
  const reportClaims = Array.isArray(report?.successful_claims) ? report.successful_claims.filter(Boolean) : [];
  const reportFailed = Array.isArray(report?.failed_claims) ? report.failed_claims.filter(Boolean) : [];
  const reportSteps = Array.isArray(report?.steps) ? report.steps.filter((s) => typeof s === 'string' && s.trim()) : [];
  const reportCaveats = Array.isArray(report?.caveats) ? report.caveats.filter((s) => typeof s === 'string' && s.trim())
    : (typeof report?.caveats === 'string' && report.caveats.trim() ? [report.caveats] : []);
  const sampledNumbers = Array.isArray(report?.sampled_issue_numbers) ? report.sampled_issue_numbers.filter((n) => n != null) : [];
  const visibleTakeExamples = isV4 ? [] : takeExamples;
  const howTake = report?.how_take && typeof report.how_take === 'object' ? report.how_take : {};
  const howTakeEntries = [['Klaim', howTake.claim], ['Assign', howTake.assign], ['PR', howTake.pr], ['Close', howTake.close]]
    .filter(([, v]) => typeof v === 'string' && v.trim());
  const botGuidance = Array.isArray(flow.bot_guidance) ? flow.bot_guidance.filter(Boolean) : [];
  const claimPct = isNum(flow.claim_success_pct) ? flow.claim_success_pct : flow.claim_first_share_pct;
  const hasTakeCounts = [flow.claimed_before_pr_count, flow.claim_checked_count, flow.closed_without_pr_count,
    flow.completed_count, flow.not_planned_count, flow.excluded_core_self_merged_count].some(isNum)
    || (isNum(flow.stuck_external_pr_count) && flow.stuck_external_pr_count > 0);
  const medianParts = [];
  if (isNum(flow.median_hours_to_claim)) medianParts.push(`claim after ${flow.median_hours_to_claim}h`);
  if (isNum(flow.median_hours_claim_to_pr)) medianParts.push(`PR ${flow.median_hours_claim_to_pr}h after claim`);
  if (isNum(flow.median_days_issue_to_close)) medianParts.push(`issue→close ${flow.median_days_issue_to_close}d`);
  const showMedianLine = (isNum(flow.median_hours_to_claim) || isNum(flow.median_hours_claim_to_pr)) && medianParts.length > 0;
  const c = p.contributing || {};
  const ways = [...(Array.isArray(p.ways_to_contribute) ? p.ways_to_contribute : [])];
  // Actionable links first: has search_url + known positive open_count rank highest
  ways.sort((a, b) => {
    const score = (w) => (w.search_url ? 2 : 0) + (isNum(w.open_count) && w.open_count > 0 ? 2 : 0) + (isNum(w.open_count) ? 1 : 0);
    return score(b) - score(a);
  });
  const examples = Array.isArray(st.examples) ? st.examples : [];
  return (
    <>
      <a className="back" href="#/">← Back to all projects</a>
      <div className="detail-head">
        <span className="owner">{p.owner || ''} · ★ {fmtInt(p.stars)} · {fmtInt(p.forks)} forks · {fmtInt(p.open_issues)} open issues</span>
        <h1>{p.full_name || p.name || p.id || ''}</h1>
        {p.description ? <p className="lede">{p.description}</p> : <p><Insufficient /></p>}
        <p>
          {p.repo_url ? <a className="btn primary" href={p.repo_url} target="_blank" rel="noopener noreferrer">View on GitHub ↗</a> : null}{' '}
          {p.homepage_url ? <a className="btn" href={p.homepage_url} target="_blank" rel="noopener noreferrer">Homepage ›</a> : null}{' '}
          {p.archived ? <span className="badge archived">Archived</span> : null}{' '}
          <span className="badge">Difficulty {difficultyText(p.difficulty)}</span>{' '}
          {p.gsoc ? <a className="badge gsoc" href={p.gsoc.url || undefined} target="_blank" rel="noopener noreferrer" title={gsocTitle(p)}>{gsocTagText(p)}</a> : null}{' '}
          {p.data_quality ? <span className="badge">Data quality: {p.data_quality}</span> : null}
        </p>
        {p.difficulty_reason ? <p className="muted">{p.difficulty_reason}</p> : null}
      </div>

      <dl className="kv" aria-label="Project facts">
        <div><dt>Stars</dt><dd>{fmtInt(p.stars)}</dd></div>
        <div><dt>Forks</dt><dd>{fmtInt(p.forks)}</dd></div>
        <div><dt>Open issues</dt><dd>{fmtInt(p.open_issues)}</dd></div>
        <div><dt>Good-first-issues</dt><dd>{isNum(p.good_first_issue_count) ? fmtInt(p.good_first_issue_count) : <Insufficient />}</dd></div>
        <div><dt>Help wanted</dt><dd>{isNum(p.help_wanted_count) ? fmtInt(p.help_wanted_count) : <Insufficient />}</dd></div>
        <div><dt>Primary language</dt><dd>{p.primary_language || <Insufficient />}</dd></div>
        <div><dt>Languages</dt><dd>{projectLanguages(p).length ? projectLanguages(p).join(', ') : <Insufficient />}</dd></div>
        <div><dt>License</dt><dd>{p.license || <Insufficient />}</dd></div>
        <div><dt>Last push</dt><dd>{fmtDate(p.last_push_at)}</dd></div>
        <div><dt>CLA / DCO</dt><dd><ClaBadge value={p.requires_cla} /></dd></div>
        {p.gsoc ? <div><dt>GSoC</dt><dd><a href={p.gsoc.url || undefined} target="_blank" rel="noopener noreferrer" title={gsocTitle(p)}>Yes — {p.gsoc.org || 'Google Summer of Code'} ({gsocYears(p).join(', ')})</a></dd></div> : null}
      </dl>
      {Array.isArray(p.topics) && p.topics.length ? <div className="tags">{p.topics.map((t) => <span className="tag" key={t}>#{t}</span>)}</div> : null}
      {Array.isArray(p.labels) && p.labels.length ? <div className="tags" style={{ marginTop: 8 }}>{p.labels.map((t) => <span className="tag" key={t}>{t}</span>)}</div> : null}

      <section className="panel" aria-labelledby="flowH">
        <h2 id="flowH">{isV4 ? 'Cara newcomer mengambil issue' : 'How newcomers take an issue'}</h2>
        <p className="muted small">{isV4
          ? <>Analisis kualitatif per-repo: issue dibaca satu-satu (komentar, timeline assign/close/cross-reference, detail PR) — bukan agregat regex. Confidence: {report.confidence || '—'}. Core self-merges excluded.</>
          : <>{scopeText} · Core self-merges excluded.</>}</p>
        {isV4 && typeof report.sample_scope === 'string' && report.sample_scope.trim()
          ? <p className="muted small take-method"><strong>Sample:</strong> {report.sample_scope}</p> : null}
        {isV4 && sampledNumbers.length && p.repo_url
          ? <p className="muted small take-method"><strong>Issue dibaca:</strong> {sampledNumbers.map((num, idx) => (
              <span key={idx}>{idx ? ', ' : ''}<a href={`${p.repo_url}/issues/${num}`} target="_blank" rel="noopener noreferrer">#{num}</a></span>
            ))}</p> : null}
        {!isV4 ? (
        <div className="stats take-stats" aria-label="How newcomers took recent closed issues">
          <div className="stat"><b>{ratioText(flow.resolved_by_newcomer_pr_count, flow.sample_size) ?? <Insufficient />}</b><span>Taken by newcomer PR</span></div>
          <div className="stat"><b>{isNum(claimPct) ? `${claimPct}%` : <Insufficient />}</b><span>Claimed first</span></div>
          <div className="stat"><b>{ratioText(flow.closed_without_pr_count, flow.sample_size) ?? <Insufficient />}</b><span>Closed without PR</span></div>
        </div>
        ) : null}
        {isV4 ? (
          <>
            {typeof report.narrative === 'string' && report.narrative.trim() ? (
              <div className="take-narrative-rich" aria-label="Analisis naratif">
                {narrativeParagraphs(report.narrative).map((para, idx) => (
                  <p key={idx} className={idx === 0 ? 'take-lead' : undefined}>{renderRichText(para)}</p>
                ))}
              </div>
            ) : null}
            {howTakeEntries.length ? (
              <>
                <h3>How take works here</h3>
                <div className="take-how-grid">
                  {howTakeEntries.map(([label, value]) => (
                    <div key={label} className="take-how-cell"><span>{label}</span><p>{value}</p></div>
                  ))}
                </div>
              </>
            ) : null}
            <h3>Klaim yang berhasil di repo ini</h3>
            {reportClaims.length ? (
              <ul className="claim-list">
                {reportClaims.map((raw, idx) => {
                  const cl = raw && typeof raw === 'object' ? raw : {};
                  return (
                    <li key={idx} className="claim-card">
                      {cl.quote ? <span>“{cl.quote}”</span> : null}
                      {cl.author_login ? <> — @{cl.author_login}</> : null}
                      {cl.issue_number != null
                        ? <> on {cl.issue_url ? <a href={cl.issue_url} target="_blank" rel="noopener noreferrer">#{cl.issue_number}</a> : `#${cl.issue_number}`}</>
                        : cl.issue_url ? <> on <a href={cl.issue_url} target="_blank" rel="noopener noreferrer">Issue ↗</a></> : null}
                      {cl.pr_number != null
                        ? <>, → {cl.pr_url ? <a href={cl.pr_url} target="_blank" rel="noopener noreferrer">PR #{cl.pr_number}</a> : `PR #${cl.pr_number}`}</>
                        : cl.pr_url ? <>, → <a href={cl.pr_url} target="_blank" rel="noopener noreferrer">PR ↗</a></> : null}
                    </li>
                  );
                })}
              </ul>
            ) : <p className="insufficient">{INSUFFICIENT} — no successful claims recorded.</p>}
            {reportFailed.length ? (
              <>
                <h3>Klaim yang gagal</h3>
                <div className="failed-claims">
                  <ul className="plain">
                    {reportFailed.map((raw, idx) => {
                      const cl = raw && typeof raw === 'object' ? raw : {};
                      return (
                        <li key={idx}>
                          {cl.author_login ? `@${cl.author_login}` : INSUFFICIENT}
                          {cl.issue_number != null
                            ? <> on {cl.issue_url ? <a href={cl.issue_url} target="_blank" rel="noopener noreferrer">#{cl.issue_number}</a> : `#${cl.issue_number}`}</>
                            : cl.issue_url ? <> on <a href={cl.issue_url} target="_blank" rel="noopener noreferrer">Issue ↗</a></> : null}
                          {cl.quote ? <> — “{cl.quote}”</> : null}
                          {cl.outcome ? <> — {cl.outcome}</> : null}
                        </li>
                      );
                    })}
                  </ul>
                </div>
              </>
            ) : null}
          </>
        ) : (
          <>
          {hasTakeCounts ? (
            <p className="muted small take-counts">
              {countText(flow.claimed_before_pr_count)} of {countText(flow.claim_checked_count)} checked claimed before their PR ·{' '}
              {countText(flow.closed_without_pr_count)} closed without a PR ·{' '}
              {countText(flow.completed_count)} completed / {countText(flow.not_planned_count)} not planned ·{' '}
              core self-merges excluded: {countText(flow.excluded_core_self_merged_count)}
              {isNum(flow.stuck_external_pr_count) && flow.stuck_external_pr_count > 0
                ? <> · {countText(flow.stuck_external_pr_count)} stuck on an external PR</> : null}
            </p>
          ) : null}
          {showMedianLine ? <p className="muted small take-counts">Median: {medianParts.join(' · ')}</p> : null}
          {flow.summary ? <p className="take-summary">{flow.summary}</p> : null}
          {successfulClaims.length ? (
            <>
              <h3>Successful claims here</h3>
              <ul className="claim-list">
                {successfulClaims.map((raw, i) => {
                  const cl = raw && typeof raw === 'object' ? raw : {};
                  return (
                    <li key={i} className="claim-card">
                      {cl.quote ? <span>“{cl.quote}”</span> : null}
                      {cl.author_login ? <> — @{cl.author_login}</> : null}
                      {cl.issue_number != null
                        ? <> on {cl.issue_url ? <a href={cl.issue_url} target="_blank" rel="noopener noreferrer">#{cl.issue_number}</a> : `#${cl.issue_number}`}</>
                        : cl.issue_url ? <> on <a href={cl.issue_url} target="_blank" rel="noopener noreferrer">Issue ↗</a></> : null}
                      {cl.pr_number != null
                        ? <>, → {cl.pr_url ? <a href={cl.pr_url} target="_blank" rel="noopener noreferrer">PR #{cl.pr_number}</a> : `PR #${cl.pr_number}`}</>
                        : cl.pr_url ? <>, → <a href={cl.pr_url} target="_blank" rel="noopener noreferrer">PR ↗</a></> : null}
                    </li>
                  );
                })}
              </ul>
            </>
          ) : null}
          {failedClaims.length ? (
            <>
              <h3>Failed claims</h3>
              <div className="failed-claims">
                <ul className="plain">
                  {failedClaims.map((raw, i) => {
                    const cl = raw && typeof raw === 'object' ? raw : {};
                    return (
                      <li key={i}>
                        {cl.author_login ? `@${cl.author_login}` : INSUFFICIENT}
                        {cl.issue_number != null
                          ? <> on {cl.issue_url ? <a href={cl.issue_url} target="_blank" rel="noopener noreferrer">#{cl.issue_number}</a> : `#${cl.issue_number}`}</>
                          : cl.issue_url ? <> on <a href={cl.issue_url} target="_blank" rel="noopener noreferrer">Issue ↗</a></> : null}
                        {cl.outcome ? <> — {cl.outcome}</> : null}
                      </li>
                    );
                  })}
                </ul>
              </div>
            </>
          ) : null}
          {botGuidance.map((raw, i) => {
            const b = raw && typeof raw === 'object' ? raw : {};
            return (
              <p key={i} className="muted small bot-guidance">
                Bot guidance:{b.bot_login ? ` @${b.bot_login}` : ''}
                {b.issue_number != null
                  ? <> on {b.issue_url ? <a href={b.issue_url} target="_blank" rel="noopener noreferrer">#{b.issue_number}</a> : `#${b.issue_number}`}</>
                  : b.issue_url ? <> on <a href={b.issue_url} target="_blank" rel="noopener noreferrer">Issue ↗</a></> : null}
                {b.quote ? <> — “{b.quote}”</> : null}
              </p>
            );
          })}
          </>
        )}
        {isV4 ? (
          <>
            <h3>Langkah take issue di repo ini</h3>
            {reportSteps.length
              ? <ol className="steps">{reportSteps.map((st, idx) => <li key={idx}>{st}</li>)}</ol>
              : <p className="insufficient">{INSUFFICIENT} — no steps recorded.</p>}
          </>
        ) : (
          <>
          <h3>Take an issue</h3>
          {takeSteps.length
            ? <ol className="steps">{takeSteps.map((s, i) => <li key={i}>{typeof s === 'string' ? s : JSON.stringify(s)}</li>)}</ol>
            : <p className="insufficient">{INSUFFICIENT} — no steps recorded.</p>}
          </>
        )}
        {flow?.pr_template_url ? (
          <p className="muted small"><a href={flow.pr_template_url} target="_blank" rel="noopener noreferrer">PR template ›</a></p>
        ) : null}
        {!isV4 ? <h3>Examples</h3> : null}
        {visibleTakeExamples.length ? (
          <div className="tablewrap">
            <table className="flow-table">
              <caption>Recent closed issues taken by newcomers</caption>
              <thead><tr><th scope="col">Issue</th><th scope="col">Taken by</th><th scope="col">How</th><th scope="col">Evidence</th></tr></thead>
              <tbody>
                {visibleTakeExamples.map((e, i) => {
                  const login = e?.taken_by_login || e?.author_login;
                  return (
                    <tr key={i}>
                      <td>
                        {e?.issue_number != null ? (e.issue_url ? <a href={e.issue_url} target="_blank" rel="noopener noreferrer">#{e.issue_number}</a> : `#${e.issue_number}`) : e?.issue_url ? <a href={e.issue_url} target="_blank" rel="noopener noreferrer">Issue ↗</a> : INSUFFICIENT}
                        {e?.issue_title ? <div className="muted small take-issue-title">{e.issue_title}</div> : null}
                      </td>
                      <td>
                        {login ? `@${login}` : INSUFFICIENT}
                        {e?.pr_number != null ? <> → {e.pr_url ? <a href={e.pr_url} target="_blank" rel="noopener noreferrer">PR #{e.pr_number}</a> : `PR #${e.pr_number}`}</> : null}
                      </td>
                      <td><TakeHowBadge e={e} /></td>
                      <td className="claim-evidence">{e?.claim_evidence ? <span className="muted small">“{e.claim_evidence}”</span> : '—'}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : isV4 ? null : <p className="insufficient">{INSUFFICIENT} — no examples recorded.</p>}
        {isV4 && reportCaveats.length
          ? <div className="muted small take-method"><strong>Caveats:</strong><ul className="plain">{reportCaveats.map((cv, idx) => <li key={idx}>{cv}</li>)}</ul></div>
          : !isV4 && flow?.method ? <p className="muted small take-method"><strong>Method:</strong> {flow.method}</p> : null}
      </section>

      <section className="panel" aria-labelledby="waysH">
        <h2 id="waysH">Ways to contribute</h2>
        <p className="muted small">Actionable issue searches first (known open count + link), then general participation.</p>
        {ways.length ? ways.map((w, i) => (
          <div className="way" key={i}>
            <h3>{w.title || w.type || 'Contribute'}</h3>
            {w.description ? <p>{w.description}</p> : null}
            <div className="row">
              {w.type ? <span className="tag">{w.type}</span> : null}
              {isNum(w.difficulty) ? <span className="tag">Difficulty {difficultyText(w.difficulty)}</span> : null}
              <span className="tag">Open: {isNum(w.open_count) ? fmtInt(w.open_count) : <Insufficient />}</span>
              {(w.labels || []).map((l) => <span className="tag" key={l}>{l}</span>)}
              {w.search_url ? <a href={w.search_url} target="_blank" rel="noopener noreferrer">Open issues ↗</a> : null}
            </div>
          </div>
        )) : <p className="insufficient">{INSUFFICIENT} — no ways recorded.</p>}
      </section>

      <section className="panel" aria-labelledby="contribH">
        <h2 id="contribH">Contributing</h2>
        <p>Guide: {c.guide_url ? <a href={c.guide_url} target="_blank" rel="noopener noreferrer">{c.guide_url}</a> : <Insufficient />}</p>
        {c.summary ? <p className="muted">{c.summary}</p> : null}
        <h3>Steps</h3>
        {Array.isArray(c.steps) && c.steps.length
          ? <ol className="steps">{c.steps.map((s, i) => <li key={i}>{typeof s === 'string' ? s : JSON.stringify(s)}</li>)}</ol>
          : <p className="insufficient">{INSUFFICIENT} — no steps recorded.</p>}
        <h3>Prerequisites</h3><ListOrInsufficient items={c.prerequisites} />
        <h3>Gotchas</h3><ListOrInsufficient items={c.gotchas} />
        <p>Requires CLA / DCO: <ClaBadge value={p.requires_cla} /></p>
      </section>

      <section className="panel" aria-labelledby="statsH">
        <h2 id="statsH">Newcomer flow stats</h2>
        <dl className="kv">
          <div><dt>Sample size</dt><dd>{isNum(st.sample_size) ? fmtInt(st.sample_size) : <Insufficient />}</dd></div>
          <div><dt>Sample window (days)</dt><dd>{isNum(st.sample_window_days) ? fmtInt(st.sample_window_days) : <Insufficient />}</dd></div>
          <div><dt>First-time merged</dt><dd>{isNum(st.first_time_merged_count) ? fmtInt(st.first_time_merged_count) : <Insufficient />}</dd></div>
          <div><dt>Median 1st response</dt><dd><Metric value={st.median_hours_first_response} format={fmtHours} /></dd></div>
          <div><dt>Median to merge</dt><dd><Metric value={st.median_days_to_merge} format={fmtDays} /></dd></div>
          <div><dt>Computed at</dt><dd>{fmtDate(st.computed_at)}</dd></div>
        </dl>
        {st.method ? <p className="muted small"><strong>Method:</strong> {st.method}</p> : <p className="insufficient">{INSUFFICIENT} — no method recorded.</p>}
        <p className="muted small">Medians are suppressed when fewer than 5 first-time merged PRs were sampled.</p>
        <div className="tablewrap">
          <table>
            <caption>Example merged first-time PRs — times to first response / merge per PR</caption>
            <thead><tr><th scope="col">PR</th><th scope="col">Title</th><th scope="col">Author</th><th scope="col">Merged</th><th scope="col">To 1st response</th><th scope="col">To merge</th></tr></thead>
            <tbody>
              {examples.length ? examples.map((e, i) => (
                <tr key={i}>
                  <td>{e.number != null ? (e.url ? <a href={e.url} target="_blank" rel="noopener noreferrer">#{e.number}</a> : `#${e.number}`) : INSUFFICIENT}</td>
                  <td>{e.title || <Insufficient />}</td>
                  <td>{e.author_login || INSUFFICIENT}</td>
                  <td>{fmtDate(e.merged_at)}</td>
                  <td><Metric value={e.time_to_first_response_hours} format={fmtHours} /></td>
                  <td><Metric value={e.time_to_merge_hours} format={fmtHours} /></td>
                </tr>
              )) : <tr><td colSpan="6"><span className="insufficient">{INSUFFICIENT}</span> — no examples recorded.</td></tr>}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel" aria-labelledby="provH">
        <h2 id="provH">Provenance</h2>
        <dl className="kv">
          <div><dt>Project id</dt><dd>{p.id || <Insufficient />}</dd></div>
          <div><dt>Full name</dt><dd>{p.full_name || <Insufficient />}</dd></div>
          <div><dt>Last researched</dt><dd>{p.last_researched_at || INSUFFICIENT}</dd></div>
          <div><dt>Dataset generated</dt><dd>{envelope?.generated_at || INSUFFICIENT}</dd></div>
          <div><dt>Schema version</dt><dd>{envelope?.schema_version ?? INSUFFICIENT}</dd></div>
          <div><dt>Data quality</dt><dd>{p.data_quality || <Insufficient />}</dd></div>
          {sourceRows(p).map(([k, v]) => <div key={k}><dt>Source · {k}</dt><dd>{v}</dd></div>)}
        </dl>
      </section>
      <a className="back" href="#/">← Back to all projects</a>
    </>
  );
}

export default function App() {
  const [envelope, setEnvelope] = useState(null);
  const [projects, setProjects] = useState([]);
  const [source, setSource] = useState('');
  const [status, setStatus] = useState('loading'); // loading |ready |error
  const [error, setError] = useState('');
  const [id, setId] = useState(() => routeId());
  const [f, setF] = useState(initialFilters);
  const set = (patch) => setF((prev) => ({ ...prev, ...patch }));

  useEffect(() => {
    const onHash = () => { setId(routeId()); window.scrollTo(0, 0); };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  const load = () => {
    setStatus('loading'); setError('');
    fetchProjects()
      .then(({ data, source: label }) => {
        setEnvelope(data); setProjects(data.projects); setSource(label); setStatus('ready');
      })
      .catch((e) => { console.error(e); setError(e.message); setStatus('error'); });
  };
  useEffect(load, []);

  // URL query params mirror filter state (hash preserved for detail routing)
  useEffect(() => {
    const p = new URLSearchParams();
    if (f.q.trim()) p.set('q', f.q.trim());
    if (f.langs.size) p.set('lang', [...f.langs].join(','));
    if (f.diff) p.set('diff', f.diff);
    if (f.minStars !== 10000) p.set('minStars', String(f.minStars));
    if (f.sort !== 'best') p.set('sort', f.sort);
    if (f.resp) p.set('resp', f.resp);
    if (f.merge) p.set('merge', f.merge);
    if (f.gfi) p.set('gfi', '1');
    if (f.gsoc) p.set('gsoc', '1');
    if (f.guide) p.set('guide', '1');
    if (f.notArchived) p.set('notArchived', '1');
    const qs = p.toString();
    window.history.replaceState(null, '', `${window.location.pathname}${qs ? `?${qs}` : ''}${window.location.hash}`);
  }, [f]);

  const langCounts = useMemo(() => {
    const m = new Map();
    projects.forEach((p) => projectLanguages(p).forEach((l) => m.set(l, (m.get(l) || 0) + 1)));
    return [...m.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  }, [projects]);

  const results = useMemo(() => {
    const q = f.q.trim();
    const minStars = Math.max(10000, parseInt(f.minStars, 10) || 10000); // >=10k floor enforced
    const respLimitH = f.resp === '24h' ? 24 : f.resp === '1wk' ? 7 * 24 : null;
    const mergeLimitD = f.merge === '1wk' ? 7 : f.merge === '1mo' ? 30 : null;
    const filtered = projects.filter((p) => {
      const st = p.newcomer_stats || {};
      if (q && searchScore(p, q) === 0) return false;
      if (f.langs.size && !projectLanguages(p).some((l) => f.langs.has(l))) return false;
      if (f.diff && p.difficulty !== Number(f.diff)) return false;
      if (!isNum(p.stars) || p.stars < minStars) return false;
      if (f.gfi && !(isNum(p.good_first_issue_count) && p.good_first_issue_count > 0)) return false;
      if (f.gsoc && !p.gsoc) return false;
      if (f.guide && !(p.contributing && p.contributing.guide_url)) return false;
      if (f.notArchived && p.archived) return false;
      // Responsiveness: null medians excluded only while a bucket is active
      if (respLimitH !== null && (!isNum(st.median_hours_first_response) || st.median_hours_first_response > respLimitH)) return false;
      if (mergeLimitD !== null && (!isNum(st.median_days_to_merge) || st.median_days_to_merge > mergeLimitD)) return false;
      return true;
    });
    const arr = [...filtered];
    if (f.sort === 'fastest-response') arr.sort((a, b) => byNumAscNullLast(a.newcomer_stats?.median_hours_first_response, b.newcomer_stats?.median_hours_first_response));
    else if (f.sort === 'fastest-merge') arr.sort((a, b) => byNumAscNullLast(a.newcomer_stats?.median_days_to_merge, b.newcomer_stats?.median_days_to_merge));
    else if (f.sort === 'stars') arr.sort((a, b) => (b.stars || 0) - (a.stars || 0));
    else if (f.sort === 'recent') arr.sort((a, b) => new Date(b.last_push_at || 0) - new Date(a.last_push_at || 0));
    else if (f.sort === 'gfi') arr.sort((a, b) => (b.good_first_issue_count || 0) - (a.good_first_issue_count || 0));
    else if (f.sort === 'name') arr.sort((a, b) => String(a.name || a.full_name || '').localeCompare(String(b.name || b.full_name || '')));
    else arr.sort((a, b) => (searchScore(b, q) - searchScore(a, q))
      || ((b.good_first_issue_count || 0) - (a.good_first_issue_count || 0))
      || byNumAscNullLast(a.newcomer_stats?.median_hours_first_response, b.newcomer_stats?.median_hours_first_response)
      || byNumAscNullLast(a.newcomer_stats?.median_days_to_merge, b.newcomer_stats?.median_days_to_merge)
      || ((b.stars || 0) - (a.stars || 0)));
    return arr;
  }, [projects, f]);

  const clearFilters = () => setF({ q: '', langs: new Set(), diff: '', minStars: 10000, sort: 'best', resp: '', merge: '', gfi: false, gsoc: false, guide: false, notArchived: false });
  const toggleLang = (l) => setF((prev) => {
    const langs = new Set(prev.langs);
    if (langs.has(l)) langs.delete(l); else langs.add(l);
    return { ...prev, langs };
  });

  const detailProject = id ? projects.find((p) => String(p.id) === id) : null;

  return (
    <>
      <nav className="apple-nav" aria-label="Site navigation">
        <div className="apple-nav-inner">
          <a className="brand" href="#/">OSS Contribution Radar</a>
          <span className="nav-note">Large projects · measured newcomer outcomes</span>
          <nav aria-label="Primary"><a href="#/">Projects</a></nav>
        </div>
      </nav>
      <div className="wrap">
        <header className="site">
          <div className="eyebrow">OSS Contribution Radar</div>
          <h1>Find a project worth your first PR</h1>
          <p className="lede">Large, active open-source projects (≥10,000★) ranked by how newcomers are actually treated: good-first-issues, contribution guides, first-response time, and time to first merge.</p>
          <p className="meta-line" role="status">
            {status === 'loading' ? 'Loading dataset…'
              : status === 'error' ? 'Dataset failed to load.'
              : `${projects.length} projects · dataset generated ${envelope?.generated_at || INSUFFICIENT} · schema ${envelope?.schema_version ?? INSUFFICIENT} · Source: ${source}`}
          </p>
        </header>

        {id ? (
          <main aria-label="Project detail">
            {status === 'loading' ? (
              <div className="state" role="status"><div className="spinner" aria-hidden="true" /><h1>Loading…</h1></div>
            ) : detailProject ? <Detail p={detailProject} envelope={envelope} /> : (
              <><a className="back" href="#/">← Back to all projects</a>
                <div className="state"><h1>Project not found</h1><p>No project with id <code>{id}</code> exists in the current dataset.</p><a className="btn primary" href="#/">Back to all projects ›</a></div></>
            )}
          </main>
        ) : (
          <main aria-label="Project list">
            <section className="controls" aria-label="Search and filters">
              <div>
                <label htmlFor="q">Search projects</label>
                <input id="q" type="search" value={f.q} placeholder="Name, owner, description, topic, language…"
                  autoComplete="off" aria-describedby="qHint" onChange={(e) => set({ q: e.target.value })} />
                <div className="hint" id="qHint">Matches name, full name, owner, description, topics, and languages.</div>
              </div>

              <div className="segmented-wrap">
                <span id="sortLabel">Sort by</span>
                <div className="segmented scrollable" role="radiogroup" aria-labelledby="sortLabel">
                  {SORTS.map(([v, label]) => (
                    <button key={v} type="button" role="radio" aria-checked={f.sort === v} onClick={() => set({ sort: v })}>{label}</button>
                  ))}
                </div>
              </div>

              <div className="segmented-wrap">
                <span id="diffLabel">Difficulty</span>
                <div className="segmented" role="radiogroup" aria-labelledby="diffLabel">
                  {[['', 'Any'], ['1', '1 Gentle'], ['2', '2 Moderate'], ['3', '3 Steep']].map(([v, label]) => (
                    <button key={v || 'any'} type="button" role="radio" aria-checked={f.diff === v} onClick={() => set({ diff: v })}>{label}</button>
                  ))}
                </div>
              </div>

              <div className="chips" role="group" aria-label="Filter by language">
                {langCounts.length ? langCounts.map(([l, n]) => (
                  <button key={l} type="button" className="chip" data-lang={l} aria-pressed={f.langs.has(l)}
                    aria-label={`Filter by ${l}`} onClick={() => toggleLang(l)}>{l} <span className="n">({n})</span></button>
                )) : <span className="muted small">Language: <Insufficient /></span>}
              </div>

              <div className="grid filters">
                <div>
                  <label htmlFor="minStars">Minimum stars</label>
                  <input id="minStars" type="number" min="10000" step="1000" value={f.minStars} inputMode="numeric" aria-describedby="starsHint"
                    onChange={(e) => {
                      const v = e.target.value;
                      // Enforce >=10k floor; allow empty while typing, clamp on render/filter
                      set({ minStars: v === '' ? '' : Math.max(10000, Number(v) || 10000) });
                    }} />
                  <div className="hint" id="starsHint">Floor enforced: all listed projects have ≥10,000★; values below 10,000 are raised to 10,000.</div>
                </div>
                <fieldset>
                  <legend>Responsiveness</legend>
                  <label htmlFor="respFilter">Median first response</label>
                  <select id="respFilter" value={f.resp} onChange={(e) => set({ resp: e.target.value })}>
                    <option value="">Any / unknown</option><option value="24h">≤ 24 hours</option><option value="1wk">≤ 1 week</option>
                  </select>
                  <label htmlFor="mergeFilter" style={{ marginTop: 10 }}>Median time to merge</label>
                  <select id="mergeFilter" value={f.merge} onChange={(e) => set({ merge: e.target.value })}>
                    <option value="">Any / unknown</option><option value="1wk">≤ 1 week</option><option value="1mo">≤ 1 month</option>
                  </select>
                  <div className="hint">Unknown (null) medians are excluded only while a bucket is active.</div>
                </fieldset>
                <fieldset>
                  <legend>Must have</legend>
                  <div className="checks">
                    <label className="check"><input type="checkbox" checked={f.gfi} onChange={(e) => set({ gfi: e.target.checked })} /><span>Has good-first-issues<span className="hint">good_first_issue_count &gt; 0</span></span></label>
                    <label className="check"><input type="checkbox" checked={f.gsoc} onChange={(e) => set({ gsoc: e.target.checked })} /><span>GSoC participant<span className="hint">org accepted into Google Summer of Code (2023–2026)</span></span></label>
                    <label className="check"><input type="checkbox" checked={f.guide} onChange={(e) => set({ guide: e.target.checked })} /><span>Has a contributing guide<span className="hint">guide_url present</span></span></label>
                    <label className="check"><input type="checkbox" checked={f.notArchived} onChange={(e) => set({ notArchived: e.target.checked })} /><span>Exclude archived<span className="hint">archived = false</span></span></label>
                  </div>
                </fieldset>
              </div>
            </section>

            <div className="toolbar">
              <span className="count" aria-live="polite">{status === 'ready' ? `${results.length} of ${projects.length} projects` : ''}</span>
              <button type="button" className="btn" onClick={clearFilters}>Clear all filters</button>
            </div>

            {status === 'loading' ? (
              <div className="state" role="status"><div className="spinner" aria-hidden="true" /><h2>Loading projects…</h2><p>Trying <code>/api/projects</code>, then <code>data/projects.json</code>.</p></div>
            ) : status === 'error' ? (
              <div className="state" role="alert"><h2>Could not load the dataset</h2><p>{error}</p>
                <p className="small">In dev, the Vite proxy forwards <code>/api</code> to <code>http://localhost:8080</code>. Serve the built app through the backend (same origin) or run <code>scripts/research.py</code> so <code>data/projects.json</code> exists.</p>
                <button type="button" className="btn primary" onClick={load}>Retry ›</button></div>
            ) : results.length === 0 ? (
              <div className="state"><h2>No projects match</h2><p>No projects satisfy the current search and filters. Try widening the responsiveness buckets or clearing filters.</p>
                <button type="button" className="btn primary" onClick={clearFilters}>Clear all filters ›</button></div>
            ) : (
              <div className="cards" aria-label="Projects">{results.map((p) => <ProjectCard key={p.id || p.full_name} p={p} />)}</div>
            )}
            <noscript><div className="state"><h2>JavaScript required</h2><p>This radar loads and filters data in your browser.</p></div></noscript>
          </main>
        )}

        <footer className="site">
          <span id="sourceStatus">Source: {status === 'ready' ? source : status === 'error' ? 'none — load failed' : '…'}</span>
          {' '}· Data: <code>/api/projects</code> (SQLite backend) with <code>data/projects.json</code> fallback, schema <span>{envelope?.schema_version ?? '—'}</span>.
          Newcomer medians are suppressed by the backend when fewer than 5 first-time merged PRs were sampled — shown here as “— insufficient data”, never 0.
        </footer>
      </div>
    </>
  );
}
