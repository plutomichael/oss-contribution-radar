package main

import (
	"database/sql"
	"log"
	"net/http"
	"os"
	"path/filepath"
	"sync"
)

// envDefault returns env[name] if set, else the first candidate that exists,
// else fallback. Candidates let "../data/..." (cwd=backend/) and
// "data/..." (cwd=repo root) both work when env is unset.
func resolveEnv(name string, candidates []string, fallback string) string {
	if v := os.Getenv(name); v != "" {
		return v
	}
	for _, c := range candidates {
		if _, err := os.Stat(c); err == nil {
			return c
		}
	}
	return fallback
}

type server struct {
	db           *sql.DB
	mu           sync.RWMutex
	dataPath     string
	frontendDir  string
	researchPath string
	refreshToken string
}

func main() {
	port := os.Getenv("PORT")
	if port == "" {
		port = "8080"
	}
	dbPath := resolveEnv("RADAR_DB", []string{"../data/radar.db", "data/radar.db"}, "../data/radar.db")
	dataPath := resolveEnv("RADAR_DATA", []string{"../data/projects.json", "data/projects.json"}, "../data/projects.json")
	frontendDir := resolveEnv("RADAR_FRONTEND", []string{"../frontend/dist", "frontend/dist"}, "../frontend/dist")

	// research.py: prefer relative to data file (../scripts/), then cwd candidates.
	researchPath := ""
	dataDir := filepath.Dir(dataPath)
	for _, c := range []string{
		filepath.Join(dataDir, "..", "scripts", "research.py"),
		"../scripts/research.py",
		"scripts/research.py",
	} {
		if _, err := os.Stat(c); err == nil {
			researchPath = filepath.Clean(c)
			break
		}
	}
	if researchPath == "" {
		researchPath = "../scripts/research.py"
	}

	// If RADAR_DATA was env-set to a synthetic path in another tree, keep
	// researchPath default per spec unless a script sits next to it; the
	// candidate loop above already handles ../scripts relative to data dir.

	db, err := openDB(dbPath)
	if err != nil {
		log.Fatalf("open db: %v", err)
	}
	defer db.Close()

	s := &server{
		db:           db,
		dataPath:     dataPath,
		frontendDir:  frontendDir,
		researchPath: researchPath,
		refreshToken: os.Getenv("RADAR_REFRESH_TOKEN"),
	}

	if err := s.maybeImport(); err != nil {
		log.Printf("warning: initial import failed: %v", err)
	} else {
		log.Printf("db ready: %d projects from %s", s.count(), dataPath)
	}

	mux := http.NewServeMux()
	mux.HandleFunc("GET /api/health", s.health)
	mux.HandleFunc("GET /api/projects", s.listProjects)
	mux.HandleFunc("GET /api/projects/{id}", s.getProject)
	mux.HandleFunc("POST /api/refresh", s.refresh)
	mux.HandleFunc("GET /data/projects.json", s.serveDataFile)
	mux.HandleFunc("GET /", s.serveFrontend)

	addr := ":" + port
	log.Printf("listening on %s (db=%s data=%s frontend=%s)", addr, dbPath, dataPath, frontendDir)
	if err := http.ListenAndServe(addr, mux); err != nil {
		log.Fatalf("serve: %v", err)
	}
}
