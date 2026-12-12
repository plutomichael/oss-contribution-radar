package main

import (
	"database/sql"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	_ "modernc.org/sqlite"
)

// envelope mirrors data/projects.json: {schema_version, generated_at, projects}
type envelope struct {
	SchemaVersion int               `json:"schema_version"`
	GeneratedAt   string            `json:"generated_at"`
	Projects      []json.RawMessage `json:"projects"`
}

// projectRecord is the subset of a research.py record needed for columns/sorting.
// The full record is preserved verbatim in payload_json.
type projectRecord struct {
	ID                  string   `json:"id"`
	FullName            string   `json:"full_name"`
	Name                string   `json:"name"`
	Owner               string   `json:"owner"`
	RepoURL             string   `json:"repo_url"`
	Description         *string  `json:"description"`
	PrimaryLanguage     *string  `json:"primary_language"`
	Topics              []string `json:"topics"`
	Stars               int      `json:"stars"`
	Forks               int      `json:"forks"`
	OpenIssues          int      `json:"open_issues"`
	LastPushAt          *string  `json:"last_push_at"`
	Archived            bool     `json:"archived"`
	License             *string  `json:"license"`
	Difficulty          *int     `json:"difficulty"`
	DataQuality         *string  `json:"data_quality"`
	GoodFirstIssueCount *int     `json:"good_first_issue_count"`
	HelpWantedCount     *int     `json:"help_wanted_count"`
	NewcomerStats       struct {
		MedianHoursFirstResponse *float64 `json:"median_hours_first_response"`
		MedianDaysToMerge        *float64 `json:"median_days_to_merge"`
	} `json:"newcomer_stats"`
}

const schemaSQL = `
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY,
  full_name TEXT,
  name TEXT,
  owner TEXT,
  repo_url TEXT,
  description TEXT,
  primary_language TEXT,
  stars INTEGER,
  forks INTEGER,
  open_issues INTEGER,
  last_push_at TEXT,
  archived INTEGER,
  license TEXT,
  difficulty INTEGER,
  data_quality TEXT,
  good_first_issue_count INTEGER,
  help_wanted_count INTEGER,
  payload_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_projects_stars ON projects(stars DESC);
CREATE INDEX IF NOT EXISTS idx_projects_language ON projects(primary_language);
CREATE INDEX IF NOT EXISTS idx_projects_difficulty ON projects(difficulty);
CREATE INDEX IF NOT EXISTS idx_projects_last_push ON projects(last_push_at DESC);
CREATE INDEX IF NOT EXISTS idx_projects_full_name ON projects(full_name);
`

func openDB(path string) (*sql.DB, error) {
	if dir := filepath.Dir(path); dir != "" && dir != "." {
		if err := os.MkdirAll(dir, 0o755); err != nil {
			return nil, fmt.Errorf("create db dir: %w", err)
		}
	}
	dsn := "file:" + path + "?_pragma=journal_mode(WAL)&_pragma=busy_timeout(5000)&_pragma=foreign_keys(ON)"
	db, err := sql.Open("sqlite", dsn)
	if err != nil {
		return nil, err
	}
	db.SetMaxOpenConns(1) // single writer; WAL + busy_timeout also set
	if _, err := db.Exec(schemaSQL); err != nil {
		db.Close()
		return nil, fmt.Errorf("init schema: %w", err)
	}
	return db, nil
}

func metaGet(db *sql.DB, key string) (string, bool) {
	var v string
	err := db.QueryRow(`SELECT value FROM meta WHERE key=?`, key).Scan(&v)
	if err != nil {
		return "", false
	}
	return v, true
}

func (s *server) importProjectsLocked(force bool) error {
	fi, err := os.Stat(s.dataPath)
	if err != nil {
		return fmt.Errorf("stat data file: %w", err)
	}
	mtimeNano := fi.ModTime().UnixNano()

	if !force {
		var count int
		_ = s.db.QueryRow(`SELECT COUNT(*) FROM projects`).Scan(&count)
		if stored, ok := metaGet(s.db, "source_mtime_unix_nano"); ok && count > 0 {
			if n, err := strconv.ParseInt(stored, 10, 64); err == nil && n == mtimeNano {
				return nil // up to date
			}
		}
		if count > 0 {
			if imp, ok := metaGet(s.db, "imported_at"); ok {
				if t, err := time.Parse(time.RFC3339Nano, imp); err == nil && !fi.ModTime().After(t) {
					// mtime not newer than import stamp; but mtime-mismatch
					// check above already handled the common case. Fall
					// through only when stamp differs, to be safe.
					if stored, ok := metaGet(s.db, "source_mtime_unix_nano"); ok {
						if n, err := strconv.ParseInt(stored, 10, 64); err == nil && n == mtimeNano {
							return nil
						}
					}
				}
			}
		}
	}

	raw, err := os.ReadFile(s.dataPath)
	if err != nil {
		return fmt.Errorf("read data file: %w", err)
	}
	var env envelope
	if err := json.Unmarshal(raw, &env); err != nil {
		return fmt.Errorf("parse data file: %w", err)
	}
	if env.Projects == nil {
		env.Projects = []json.RawMessage{}
	}

	tx, err := s.db.Begin()
	if err != nil {
		return err
	}
	defer tx.Rollback()
	if _, err := tx.Exec(`DELETE FROM projects`); err != nil {
		return err
	}
	stmt, err := tx.Prepare(`INSERT OR REPLACE INTO projects
		(id, full_name, name, owner, repo_url, description, primary_language,
		 stars, forks, open_issues, last_push_at, archived, license, difficulty,
		 data_quality, good_first_issue_count, help_wanted_count, payload_json)
		VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)`)
	if err != nil {
		return err
	}
	defer stmt.Close()

	for _, p := range env.Projects {
		var rec projectRecord
		if err := json.Unmarshal(p, &rec); err != nil {
			return fmt.Errorf("parse project record: %w", err)
		}
		if rec.ID == "" {
			continue
		}
		archived := 0
		if rec.Archived {
			archived = 1
		}
		if _, err := stmt.Exec(
			rec.ID, nullStr(rec.FullName), nullStr(rec.Name), nullStr(rec.Owner),
			nullStr(rec.RepoURL), ptrStr(rec.Description), ptrStr(rec.PrimaryLanguage),
			rec.Stars, rec.Forks, rec.OpenIssues, ptrStr(rec.LastPushAt), archived,
			ptrStr(rec.License), ptrInt(rec.Difficulty), ptrStr(rec.DataQuality),
			ptrInt(rec.GoodFirstIssueCount), ptrInt(rec.HelpWantedCount),
			string(p),
		); err != nil {
			return fmt.Errorf("insert %s: %w", rec.ID, err)
		}
	}
	meta := map[string]string{
		"schema_version":         strconv.Itoa(env.SchemaVersion),
		"generated_at":           env.GeneratedAt,
		"imported_at":            time.Now().UTC().Format(time.RFC3339Nano),
		"source_mtime_unix_nano": strconv.FormatInt(mtimeNano, 10),
		"source_path":            s.dataPath,
		"project_count":          strconv.Itoa(len(env.Projects)),
	}
	mstmt, err := tx.Prepare(`INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value`)
	if err != nil {
		return err
	}
	defer mstmt.Close()
	for k, v := range meta {
		if _, err := mstmt.Exec(k, v); err != nil {
			return err
		}
	}
	return tx.Commit()
}

func nullStr(s string) any {
	if s == "" {
		return nil
	}
	return s
}
func ptrStr(p *string) any {
	if p == nil {
		return nil
	}
	return *p
}
func ptrInt(p *int) any {
	if p == nil {
		return nil
	}
	return *p
}

func (s *server) maybeImport() error {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.importProjectsLocked(false)
}

func (s *server) forceImport() error {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.importProjectsLocked(true)
}

func (s *server) count() int {
	var n int
	_ = s.db.QueryRow(`SELECT COUNT(*) FROM projects`).Scan(&n)
	return n
}

func (s *server) generatedAt() string {
	v, _ := metaGet(s.db, "generated_at")
	return v
}

func (s *server) schemaVersion() int {
	if v, ok := metaGet(s.db, "schema_version"); ok {
		n, _ := strconv.Atoi(strings.TrimSpace(v))
		if n != 0 {
			return n
		}
	}
	return 1
}
