/* Data layer: backend API first, static JSON fallback.
   Both return the same envelope: { schema_version, generated_at, projects: [...] }
   (also tolerates a bare projects array). */
async function fetchEnvelope(url) {
  const res = await fetch(url, { headers: { Accept: 'application/json' } });
  if (!res.ok) throw new Error(`HTTP ${res.status} fetching ${url}`);
  const json = await res.json();
  if (Array.isArray(json)) return { schema_version: null, generated_at: null, projects: json };
  if (!json || !Array.isArray(json.projects)) {
    throw new Error(`Unexpected shape from ${url}: expected {generated_at, projects:[...]}`);
  }
  return json;
}

export async function fetchProjects() {
  let apiError = null;
  try {
    const data = await fetchEnvelope('/api/projects');
    return { data, source: 'API · SQLite', sourceUrl: '/api/projects' };
  } catch (e) {
    apiError = e;
  }
  try {
    const data = await fetchEnvelope('./data/projects.json');
    return { data, source: 'static JSON fallback', sourceUrl: './data/projects.json' };
  } catch (fallbackError) {
    const err = new Error(
      `Could not load projects. API failed (${apiError ? apiError.message : 'not tried'}); ` +
      `static fallback failed (${fallbackError.message}). ` +
      'Start the backend on :8080 / serve via the API, or run scripts/research.py to write data/projects.json.',
    );
    err.cause = fallbackError;
    throw err;
  }
}
