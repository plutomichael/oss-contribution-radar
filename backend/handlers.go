package main

import (
	"crypto/subtle"
	"encoding/json"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"time"
)

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

func writeErr(w http.ResponseWriter, status int, msg string) {
	writeJSON(w, status, map[string]any{"error": msg})
}

func (s *server) health(w http.ResponseWriter, r *http.Request) {
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":           true,
		"db_projects":  s.count(),
		"generated_at": s.generatedAt(),
	})
}

type listedProject struct {
	rec     projectRecord
	payload json.RawMessage
}

func (s *server) listProjects(w http.ResponseWriter, r *http.Request) {
	q := strings.TrimSpace(r.URL.Query().Get("q"))
	lang := strings.TrimSpace(r.URL.Query().Get("lang"))
	difficultyStr := strings.TrimSpace(r.URL.Query().Get("difficulty"))
	minStarsStr := strings.TrimSpace(r.URL.Query().Get("min_stars"))
	sortKey := strings.ToLower(strings.TrimSpace(r.URL.Query().Get("sort")))

	query := `SELECT payload_json FROM projects WHERE 1=1`
	var args []any
	if lang != "" {
		query += ` AND LOWER(primary_language)=LOWER(?)`
		args = append(args, lang)
	}
	if difficultyStr != "" {
		n, err := strconv.Atoi(difficultyStr)
		if err != nil {
			writeErr(w, http.StatusBadRequest, "difficulty must be an integer")
			return
		}
		query += ` AND difficulty=?`
		args = append(args, n)
	}
	if minStarsStr != "" {
		n, err := strconv.Atoi(minStarsStr)
		if err != nil {
			writeErr(w, http.StatusBadRequest, "min_stars must be an integer")
			return
		}
		query += ` AND stars>=?`
		args = append(args, n)
	}
	rows, err := s.db.Query(query, args...)
	if err != nil {
		writeErr(w, http.StatusInternalServerError, "db error")
		return
	}
	defer rows.Close()

	items := []listedProject{}
	for rows.Next() {
		var payload string
		if err := rows.Scan(&payload); err != nil {
			writeErr(w, http.StatusInternalServerError, "db error")
			return
		}
		var rec projectRecord
		if err := json.Unmarshal([]byte(payload), &rec); err != nil {
			continue
		}
		if q != "" && !matchesQuery(rec, q) {
			continue
		}
		items = append(items, listedProject{rec: rec, payload: json.RawMessage(payload)})
	}
	if err := rows.Err(); err != nil {
		writeErr(w, http.StatusInternalServerError, "db error")
		return
	}

	sortProjects(items, sortKey)

	payloads := make([]json.RawMessage, 0, len(items))
	for _, it := range items {
		payloads = append(payloads, it.payload)
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"schema_version": s.schemaVersion(),
		"generated_at":   s.generatedAt(),
		"projects":       payloads,
	})
}

func matchesQuery(rec projectRecord, q string) bool {
	ql := strings.ToLower(q)
	fields := []string{rec.FullName, rec.Name, rec.Owner, rec.RepoURL}
	if rec.Description != nil {
		fields = append(fields, *rec.Description)
	}
	if rec.PrimaryLanguage != nil {
		fields = append(fields, *rec.PrimaryLanguage)
	}
	fields = append(fields, rec.Topics...)
	for _, f := range fields {
		if strings.Contains(strings.ToLower(f), ql) {
			return true
		}
	}
	return false
}

func sortProjects(items []listedProject, key string) {
	nameLess := func(a, b listedProject) bool {
		an := strings.ToLower(firstNonEmpty(a.rec.Name, a.rec.FullName))
		bn := strings.ToLower(firstNonEmpty(b.rec.Name, b.rec.FullName))
		if an != bn {
			return an < bn
		}
		return strings.ToLower(a.rec.FullName) < strings.ToLower(b.rec.FullName)
	}
	// Stable sort with name tie-breaker for determinism.
	switch key {
	case "first_response":
		sort.SliceStable(items, func(i, j int) bool {
			a, b := items[i].rec.NewcomerStats.MedianHoursFirstResponse, items[j].rec.NewcomerStats.MedianHoursFirstResponse
			if a == nil && b == nil {
				return nameLess(items[i], items[j])
			}
			if a == nil {
				return false // nulls last
			}
			if b == nil {
				return true
			}
			if *a != *b {
				return *a < *b
			}
			return nameLess(items[i], items[j])
		})
	case "merge":
		sort.SliceStable(items, func(i, j int) bool {
			a, b := items[i].rec.NewcomerStats.MedianDaysToMerge, items[j].rec.NewcomerStats.MedianDaysToMerge
			if a == nil && b == nil {
				return nameLess(items[i], items[j])
			}
			if a == nil {
				return false
			}
			if b == nil {
				return true
			}
			if *a != *b {
				return *a < *b
			}
			return nameLess(items[i], items[j])
		})
	case "gfi":
		sort.SliceStable(items, func(i, j int) bool {
			a, b := gfiVal(items[i].rec), gfiVal(items[j].rec)
			if a != b {
				return a > b
			}
			return nameLess(items[i], items[j])
		})
	case "name":
		sort.SliceStable(items, func(i, j int) bool { return nameLess(items[i], items[j]) })
	case "recent":
		sort.SliceStable(items, func(i, j int) bool {
			a, b := parseTime(items[i].rec.LastPushAt), parseTime(items[j].rec.LastPushAt)
			if !a.Equal(b) {
				return a.After(b) // null/zero last
			}
			return nameLess(items[i], items[j])
		})
	case "stars", "":
		sort.SliceStable(items, func(i, j int) bool {
			if items[i].rec.Stars != items[j].rec.Stars {
				return items[i].rec.Stars > items[j].rec.Stars
			}
			return nameLess(items[i], items[j])
		})
	default:
		sort.SliceStable(items, func(i, j int) bool {
			if items[i].rec.Stars != items[j].rec.Stars {
				return items[i].rec.Stars > items[j].rec.Stars
			}
			return nameLess(items[i], items[j])
		})
	}
}

func gfiVal(r projectRecord) int {
	if r.GoodFirstIssueCount == nil {
		return 0
	}
	return *r.GoodFirstIssueCount
}
func firstNonEmpty(a, b string) string {
	if a != "" {
		return a
	}
	return b
}
func parseTime(p *string) time.Time {
	if p == nil || *p == "" {
		return time.Time{}
	}
	if t, err := time.Parse(time.RFC3339, *p); err == nil {
		return t
	}
	if t, err := time.Parse("2006-01-02", *p); err == nil {
		return t
	}
	return time.Time{}
}

func (s *server) getProject(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	var payload string
	err := s.db.QueryRow(`SELECT payload_json FROM projects WHERE id=?`, id).Scan(&payload)
	if err != nil {
		writeErr(w, http.StatusNotFound, "not found")
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusOK)
	_, _ = w.Write([]byte(payload))
}

func (s *server) refresh(w http.ResponseWriter, r *http.Request) {
	if s.refreshToken == "" {
		writeErr(w, http.StatusForbidden, "refresh disabled")
		return
	}
	got := r.Header.Get("X-Refresh-Token")
	if subtle.ConstantTimeCompare([]byte(got), []byte(s.refreshToken)) != 1 {
		writeErr(w, http.StatusForbidden, "forbidden")
		return
	}
	cmd := exec.Command("python3", s.researchPath)
	cmd.Env = os.Environ()
	out, err := cmd.CombinedOutput()
	if err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]any{
			"error":  "research.py failed",
			"detail": strings.TrimSpace(string(out)),
		})
		return
	}
	if err := s.forceImport(); err != nil {
		writeJSON(w, http.StatusInternalServerError, map[string]any{"error": err.Error()})
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"ok":           true,
		"db_projects":  s.count(),
		"generated_at": s.generatedAt(),
	})
}

func (s *server) serveDataFile(w http.ResponseWriter, r *http.Request) {
	f, err := os.Open(s.dataPath)
	if err != nil {
		writeErr(w, http.StatusNotFound, "not found")
		return
	}
	defer f.Close()
	w.Header().Set("Content-Type", "application/json")
	http.ServeContent(w, r, filepath.Base(s.dataPath), time.Time{}, f)
}

func (s *server) serveFrontend(w http.ResponseWriter, r *http.Request) {
	root, err := filepath.Abs(s.frontendDir)
	if err != nil {
		writeErr(w, http.StatusNotFound, "not found")
		return
	}
	clean := filepath.Clean("/" + r.URL.Path)
	target := filepath.Join(root, clean)
	rel, err := filepath.Rel(root, target)
	if err != nil || rel == ".." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) {
		writeErr(w, http.StatusForbidden, "forbidden")
		return
	}
	info, err := os.Stat(target)
	if err == nil && !info.IsDir() {
		http.ServeFile(w, r, target)
		return
	}
	if err == nil && info.IsDir() {
		idx := filepath.Join(target, "index.html")
		if _, err := os.Stat(idx); err == nil {
			http.ServeFile(w, r, idx)
			return
		}
	}
	// SPA fallback for non-API paths.
	if strings.HasPrefix(r.URL.Path, "/api/") {
		writeErr(w, http.StatusNotFound, "not found")
		return
	}
	if filepath.Ext(clean) != "" {
		writeErr(w, http.StatusNotFound, "not found")
		return
	}
	idx := filepath.Join(root, "index.html")
	if _, err := os.Stat(idx); err == nil {
		http.ServeFile(w, r, idx)
		return
	}
	writeErr(w, http.StatusNotFound, "not found")
}
