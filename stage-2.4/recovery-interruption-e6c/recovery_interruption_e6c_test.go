package prepare

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/sqlrs/engine-local/internal/prepare/queue"
	engineRuntime "github.com/sqlrs/engine-local/internal/runtime"
	"github.com/sqlrs/engine-local/internal/statefs"
	"github.com/sqlrs/engine-local/internal/store"
)

const (
	e6cJob   = "job-1" // newManagerWithDeps uses a fixed ID generator.
	e6cTask  = "execute-0"
	e6cProbe = "E6C fixture payload\n"
)

// e6cAudit survives process exits independently of the catalog being observed.
type e6cAudit struct {
	t    *testing.T
	path string
}

func (a e6cAudit) record(operation string) {
	f, err := os.OpenFile(a.path, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0600)
	faultModelMust(a.t, err)
	_, err = fmt.Fprintln(f, operation)
	faultModelMust(a.t, err)
	faultModelMust(a.t, f.Close())
}

func (a e6cAudit) counts() map[string]int {
	counts := map[string]int{
		"create_state_calls": 0, "create_state_ok": 0, "snapshot_calls": 0,
		"snapshot_ok": 0, "psql_calls": 0, "execute_success_writes": 0,
		"runtime_starts": 0, "create_instance_calls": 0, "create_instance_ok": 0,
	}
	data, err := os.ReadFile(a.path)
	if !os.IsNotExist(err) {
		faultModelMust(a.t, err)
	}
	for _, operation := range strings.Fields(string(data)) {
		counts[operation]++
	}
	return counts
}

type e6cStore struct {
	store.Store
	audit e6cAudit
}

func (s e6cStore) CreateState(ctx context.Context, entry store.StateCreate) error {
	s.audit.record("create_state_calls")
	err := s.Store.CreateState(ctx, entry)
	if err == nil {
		s.audit.record("create_state_ok")
	}
	return err
}

func (s e6cStore) CreateInstance(ctx context.Context, entry store.InstanceCreate) error {
	s.audit.record("create_instance_calls")
	err := s.Store.CreateInstance(ctx, entry)
	if err == nil {
		s.audit.record("create_instance_ok")
	}
	return err
}

type e6cStateFS struct {
	statefs.StateFS
	audit e6cAudit
}

func (f e6cStateFS) Snapshot(ctx context.Context, src, dst string) error {
	f.audit.record("snapshot_calls")
	err := f.StateFS.Snapshot(ctx, src, dst)
	if err == nil {
		f.audit.record("snapshot_ok")
	}
	return err
}

type e6cRuntime struct {
	fakeRuntime
	audit e6cAudit
}

func (r *e6cRuntime) Start(ctx context.Context, req engineRuntime.StartRequest) (engineRuntime.Instance, error) {
	r.audit.record("runtime_starts")
	return r.fakeRuntime.Start(ctx, req)
}

type e6cPsql struct {
	fakePsqlRunner
	rt *e6cRuntime
}

func (p *e6cPsql) Run(ctx context.Context, instance engineRuntime.Instance, req PsqlRunRequest) (string, error) {
	p.rt.audit.record("psql_calls")
	start := p.rt.startCalls[len(p.rt.startCalls)-1]
	faultModelWrite(p.rt.audit.t, filepath.Join(start.DataDir, "probe"), e6cProbe)
	return p.fakePsqlRunner.Run(ctx, instance, req)
}

type e6cQueue struct {
	queue.Store
	audit         e6cAudit
	beforeSuccess func()
	afterSuccess  func()
}

// UpdateTask intercepts the SQLite write used by the coordinator in
// loadOrPlanTasks. The second exit is after the real write and before the
// coordinator can append the task event or create an instance.
func (q e6cQueue) UpdateTask(ctx context.Context, jobID, taskID string, update queue.TaskUpdate) error {
	checkpoint := jobID == e6cJob && taskID == e6cTask && update.Status != nil && *update.Status == StatusSucceeded
	if checkpoint && q.beforeSuccess != nil {
		q.beforeSuccess()
	}
	err := q.Store.UpdateTask(ctx, jobID, taskID, update)
	if err == nil && checkpoint {
		q.audit.record("execute_success_writes")
		if q.afterSuccess != nil {
			q.afterSuccess()
		}
	}
	return err
}

// TestFaultModelE6CRecoveryInterruption runs one phase in a disposable process.
// The experiment runner supplies a fresh directory per run and checks the
// trace across the three processes.
func TestFaultModelE6CRecoveryInterruption(t *testing.T) {
	phase := os.Getenv("SQLRS_E6C_PHASE")
	if phase == "" {
		t.Skip("run with the E6C experiment runner")
	}
	root := os.Getenv("SQLRS_E6C_ROOT")
	if root == "" || !filepath.IsAbs(root) {
		t.Fatal("expected absolute SQLRS_E6C_ROOT")
	}
	dbPath := filepath.Join(root, "state.db")
	db := faultModelOpen(t, dbPath)
	var journalMode string
	var synchronous int
	faultModelMust(t, db.QueryRow("PRAGMA journal_mode").Scan(&journalMode))
	faultModelMust(t, db.QueryRow("PRAGMA synchronous").Scan(&synchronous))
	t.Logf("phase=%s pid=%d journal_mode=%s synchronous=%d", phase, os.Getpid(), journalMode, synchronous)

	st, q := faultModelStores(t, db)
	audit := e6cAudit{t: t, path: filepath.Join(root, "operations.log")}
	stateRoot := filepath.Join(root, "state-store")
	files := e6cStateFS{StateFS: statefs.NewManager(statefs.Options{Backend: "copy", StateStoreRoot: stateRoot}), audit: audit}
	observe := func(event string) {
		reader := faultModelReadOnly(t, dbPath)
		defer reader.Close()
		e6cObserve(t, event, phase, reader, files, stateRoot, audit)
	}
	writes := e6cQueue{Store: q, audit: audit}
	switch phase {
	case "prepare":
		writes.beforeSuccess = func() {
			observe("published_before_initial_exit")
			os.Exit(71)
		}
	case "recover-interrupt":
		observe("opened_after_initial_exit")
		writes.beforeSuccess = func() { observe("first_recovery_before_checkpoint") }
		writes.afterSuccess = func() {
			observe("checkpoint_before_second_exit")
			os.Exit(72)
		}
	case "recover-resume":
		observe("reopened_after_second_exit")
	default:
		t.Fatalf("unknown E6C phase %q", phase)
	}

	rt := &e6cRuntime{audit: audit}
	rt.instance.ID = "runtime-" + phase
	m := newManagerWithDeps(t, e6cStore{Store: st, audit: audit}, writes, &testDeps{
		stateRoot: stateRoot, validate: files.Validate, psql: &e6cPsql{rt: rt},
	})
	m.statefs = files
	m.runtime = rt
	if phase == "prepare" {
		_, err := m.Submit(t.Context(), Request{PrepareKind: "psql", ImageID: "postgres:17", PsqlArgs: []string{"-c", "select 42"}})
		faultModelMust(t, err)
		t.Fatal("initial exit hook was not reached")
	}
	faultModelMust(t, m.Recover(t.Context()))
	if phase == "recover-interrupt" {
		t.Fatal("recovery exit hook was not reached")
	}
	observe("after_resumed_recovery")
	faultModelMust(t, m.Recover(t.Context()))
	observe("after_terminal_recover")
	faultModelMust(t, db.Close())
}

type e6cTrace struct {
	Event              string            `json:"event"`
	Phase              string            `json:"phase"`
	PID                int               `json:"pid"`
	JobID              string            `json:"job_id"`
	JobStatus          string            `json:"job_status"`
	TaskID             string            `json:"task_id"`
	SavedStage         string            `json:"saved_stage"`
	TaskFinishedAt     sql.NullString    `json:"task_finished_at"`
	SuccessEvents      int               `json:"execute_success_events"`
	InstanceTaskID     string            `json:"instance_task_id"`
	InstanceTaskStatus string            `json:"instance_task_status"`
	StateID            string            `json:"state_id"`
	AttemptID          *string           `json:"attempt_id"`
	ResultStateID      string            `json:"result_state_id"`
	ResultInstanceID   string            `json:"result_instance_id"`
	States             int               `json:"states_for_target"`
	TotalStates        int               `json:"states_total"`
	Instances          int               `json:"instances_for_target"`
	TotalInstances     int               `json:"instances_total"`
	InstanceID         string            `json:"instance_id"`
	RuntimeID          string            `json:"instance_runtime_id"`
	RuntimeDir         string            `json:"instance_runtime_dir"`
	UseCount           int               `json:"use_count"`
	Operations         map[string]int    `json:"operations"`
	RepeatedOperations map[string]int    `json:"repeated_operations"`
	SnapshotFiles      map[string]string `json:"snapshot_file_sha256"`
	WorkingProbeSHA256 string            `json:"working_probe_sha256"`
	MarkerValid        bool              `json:"marker_valid"`
}

func e6cObserve(t *testing.T, event, phase string, db *sql.DB, stateFS statefs.StateFS, root string, audit e6cAudit) {
	t.Helper()
	row := e6cTrace{Event: event, Phase: phase, PID: os.Getpid(), JobID: e6cJob, TaskID: e6cTask,
		SnapshotFiles: make(map[string]string), Operations: audit.counts(), RepeatedOperations: make(map[string]int)}
	for _, op := range []string{"create_state_calls", "snapshot_calls", "psql_calls", "execute_success_writes", "create_instance_calls"} {
		row.RepeatedOperations[op] = max(0, row.Operations[op]-1)
	}
	var imageID string
	var resultJSON sql.NullString
	faultModelMust(t, db.QueryRow(`SELECT j.status,j.result_json,t.status,t.finished_at,t.output_state_id
		FROM prepare_jobs j JOIN prepare_tasks t ON t.job_id=j.job_id WHERE j.job_id=? AND t.task_id=?`,
		row.JobID, row.TaskID).Scan(&row.JobStatus, &resultJSON, &row.SavedStage, &row.TaskFinishedAt, &row.StateID))
	faultModelMust(t, db.QueryRow(`SELECT task_id,status FROM prepare_tasks WHERE job_id=? AND type='prepare_instance'`, row.JobID).
		Scan(&row.InstanceTaskID, &row.InstanceTaskStatus))
	faultModelMust(t, db.QueryRow(`SELECT count(*) FROM prepare_events WHERE job_id=? AND task_id=? AND status='succeeded'`, row.JobID, row.TaskID).
		Scan(&row.SuccessEvents))
	faultModelMust(t, db.QueryRow(`SELECT count(*) FROM states WHERE state_id=?`, row.StateID).Scan(&row.States))
	faultModelMust(t, db.QueryRow(`SELECT count(*) FROM states`).Scan(&row.TotalStates))
	faultModelMust(t, db.QueryRow(`SELECT count(*) FROM instances WHERE state_id=?`, row.StateID).Scan(&row.Instances))
	faultModelMust(t, db.QueryRow(`SELECT count(*) FROM instances`).Scan(&row.TotalInstances))
	faultModelMust(t, db.QueryRow(`SELECT image_id,coalesce(use_count,0) FROM states WHERE state_id=?`, row.StateID).Scan(&imageID, &row.UseCount))
	if resultJSON.Valid {
		var result Result
		faultModelMust(t, json.Unmarshal([]byte(resultJSON.String), &result))
		row.ResultStateID, row.ResultInstanceID = result.StateID, result.InstanceID
	}
	err := db.QueryRow(`SELECT instance_id,runtime_id,runtime_dir FROM instances WHERE state_id=? ORDER BY instance_id LIMIT 1`, row.StateID).
		Scan(&row.InstanceID, &row.RuntimeID, &row.RuntimeDir)
	if err != sql.ErrNoRows {
		faultModelMust(t, err)
	}

	paths, err := resolveStatePaths(root, imageID, row.StateID, stateFS)
	faultModelMust(t, err)
	row.MarkerValid = statefs.VerifyPublishedMarker(paths.stateDir, stateFS.Kind()) == nil
	faultModelMust(t, filepath.WalkDir(paths.stateDir, func(path string, entry fs.DirEntry, err error) error {
		if err != nil || entry.IsDir() {
			return err
		}
		if !entry.Type().IsRegular() {
			return fmt.Errorf("unexpected snapshot resource %s", path)
		}
		rel, err := filepath.Rel(paths.stateDir, path)
		if err != nil {
			return err
		}
		data, err := os.ReadFile(path)
		if err == nil {
			row.SnapshotFiles[rel] = fmt.Sprintf("%x", sha256.Sum256(data))
		}
		return err
	}))
	probe, err := os.ReadFile(filepath.Join(root, "jobs", row.JobID, "runtime", "probe"))
	faultModelMust(t, err)
	row.WorkingProbeSHA256 = fmt.Sprintf("%x", sha256.Sum256(probe))

	payload, err := json.Marshal(row)
	faultModelMust(t, err)
	fmt.Printf("E6C_TRACE %s\n", payload)
}
