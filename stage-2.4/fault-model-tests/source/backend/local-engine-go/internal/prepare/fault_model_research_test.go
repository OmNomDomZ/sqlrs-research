package prepare

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"net/url"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"

	"github.com/sqlrs/engine-local/internal/instanceaccess"
	"github.com/sqlrs/engine-local/internal/managedidentity"
	"github.com/sqlrs/engine-local/internal/prepare/queue"
	engineRuntime "github.com/sqlrs/engine-local/internal/runtime"
	"github.com/sqlrs/engine-local/internal/statefs"
	"github.com/sqlrs/engine-local/internal/store"
	storesqlite "github.com/sqlrs/engine-local/internal/store/sqlite"
)

const faultModelProbe = "42\n"

var errFaultModel = errors.New("injected fixture failure")

// faultModelStateStore observes the boundary before and after the real SQLite write.
type faultModelStateStore struct {
	store.Store
	create func(context.Context, store.StateCreate) error
	calls  int
}

func (s *faultModelStateStore) CreateState(ctx context.Context, entry store.StateCreate) error {
	s.calls++
	if s.create != nil {
		return s.create(ctx, entry)
	}
	return s.Store.CreateState(ctx, entry)
}

// faultModelCopy counts real file copies of fixture data, without claiming native PGDATA.
type faultModelCopy struct {
	statefs.StateFS
	snapshots int
}

func (f *faultModelCopy) Snapshot(ctx context.Context, src, dst string) error {
	f.snapshots++
	return f.StateFS.Snapshot(ctx, src, dst)
}

func faultModelMust(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func faultModelOpen(t *testing.T, path string) *sql.DB {
	t.Helper()
	db, err := sql.Open("sqlite", path)
	faultModelMust(t, err)
	t.Cleanup(func() { _ = db.Close() })
	return db
}

func faultModelReadOnly(t *testing.T, path string) *sql.DB {
	t.Helper()
	dsn := url.URL{Scheme: "file", Path: path, RawQuery: "mode=ro"}
	return faultModelOpen(t, dsn.String())
}

func faultModelDBPath(t *testing.T, db *sql.DB) string {
	t.Helper()
	var path string
	faultModelMust(t, db.QueryRow("SELECT file FROM pragma_database_list WHERE name='main'").Scan(&path))
	if path == "" {
		t.Fatal("expected a file-backed SQLite store")
	}
	return path
}

type faultModelRows struct{ states, instances, uses int }

func faultModelCatalog(t *testing.T, db *sql.DB) faultModelRows {
	t.Helper()
	var rows faultModelRows
	faultModelMust(t, db.QueryRow(`SELECT (SELECT count(*) FROM states),
		(SELECT count(*) FROM instances), (SELECT coalesce(sum(use_count),0) FROM states)`).
		Scan(&rows.states, &rows.instances, &rows.uses))
	return rows
}

func faultModelExpectCatalog(t *testing.T, db *sql.DB, want faultModelRows) {
	t.Helper()
	got := faultModelCatalog(t, db)
	t.Logf("SQLite states=%d instances=%d use_count=%d", got.states, got.instances, got.uses)
	if got != want {
		t.Fatalf("catalog: got %+v, want %+v", got, want)
	}
}

func faultModelWrite(t *testing.T, path, value string) {
	t.Helper()
	faultModelMust(t, os.MkdirAll(filepath.Dir(path), 0700))
	faultModelMust(t, os.WriteFile(path, []byte(value), 0600))
}

func faultModelRead(t *testing.T, path, want string) {
	t.Helper()
	got, err := os.ReadFile(path)
	faultModelMust(t, err)
	if string(got) != want {
		t.Fatalf("%s: got %q, want %q", filepath.Base(path), got, want)
	}
}

func faultModelAbsent(t *testing.T, path string) {
	t.Helper()
	if _, err := os.Lstat(path); !os.IsNotExist(err) {
		t.Fatalf("expected %s absent, stat error=%v", filepath.Base(path), err)
	}
}

func faultModelStores(t *testing.T, db *sql.DB) (*storesqlite.Store, *queue.SQLiteStore) {
	t.Helper()
	st, err := storesqlite.New(db)
	faultModelMust(t, err)
	q, err := queue.New(db)
	faultModelMust(t, err)
	return st, q
}

func faultModelTask(t *testing.T, m *PrepareService, p preparedRequest, input TaskInput) (taskState, statePaths) {
	t.Helper()
	id := psqlOutputStateID(t, m, p, input)
	paths, err := resolveStatePaths(m.stateStoreRoot, p.effectiveImageID(), id, m.statefs)
	faultModelMust(t, err)
	return taskState{PlanTask: PlanTask{TaskID: "execute-0", Type: "state_execute", Input: &input, OutputStateID: id}}, paths
}

// faultModelPsqlBoundary uses the basic executor and real SQLite/files. The
// native managed password proof is outside this fixture.
func faultModelPsqlBoundary(t *testing.T, afterMetadata bool) {
	ctx := t.Context()
	root := t.TempDir()
	path := filepath.Join(root, "state.db")
	st, q := faultModelStores(t, faultModelOpen(t, path))
	reader := faultModelReadOnly(t, path)
	fs := &faultModelCopy{StateFS: statefs.NewManager(statefs.Options{Backend: "copy", StateStoreRoot: root})}
	writes := &faultModelStateStore{Store: st}
	m := newManagerWithDeps(t, writes, q, &testDeps{stateRoot: root})
	m.statefs = fs
	p, err := m.prepareRequest(Request{PrepareKind: "psql", ImageID: "postgres:test", PsqlArgs: []string{"-c", "select 42"}})
	faultModelMust(t, err)
	task, paths := faultModelTask(t, m, p, TaskInput{Kind: "image", ID: "postgres:test"})
	dataDir := filepath.Join(root, "working")
	faultModelWrite(t, filepath.Join(dataDir, "probe"), faultModelProbe)
	runner := m.registerRunner("job-1", func() {})
	t.Cleanup(func() { m.unregisterRunner("job-1") })
	runner.setRuntime(&jobRuntime{dataDir: dataDir, instance: engineRuntime.Instance{ID: "runtime-1"}})
	marker := stateBuildMarkerPath(paths.stateDir, "copy")
	lock := stateBuildLockPath(paths.stateDir, "copy")
	writes.create = func(ctx context.Context, entry store.StateCreate) error {
		if entry.StateID != task.OutputStateID {
			t.Fatalf("unexpected output state %s", entry.StateID)
		}
		faultModelRead(t, filepath.Join(paths.stateDir, "probe"), faultModelProbe)
		faultModelAbsent(t, marker)
		if _, err := os.Stat(lock); err != nil {
			t.Fatalf("build lock: %v", err)
		}
		t.Logf("CreateState boundary: snapshot present, lock present, marker absent, snapshot calls=%d", fs.snapshots)
		faultModelExpectCatalog(t, reader, faultModelRows{})
		if !afterMetadata {
			return errFaultModel
		}
		if err := st.CreateState(ctx, entry); err != nil {
			return err
		}
		faultModelExpectCatalog(t, reader, faultModelRows{states: 1})
		// A directory at the marker path forces WriteFile to fail even under root.
		return os.Mkdir(marker, 0700)
	}

	output, problem := m.executeStateTask(ctx, "job-1", p, task)
	if output != "" || problem == nil || problem.Code != "internal_error" {
		t.Fatalf("publication result=%q error=%+v", output, problem)
	}
	t.Logf("returned code=%s message=%s details=%s", problem.Code, problem.Message, problem.Details)
	wantMessage := "cannot store state"
	wantRows := faultModelRows{}
	if afterMetadata {
		wantMessage = "cannot write state marker"
		wantRows.states = 1
		faultModelRead(t, filepath.Join(paths.stateDir, "probe"), faultModelProbe)
		if err := statefs.VerifyPublishedMarker(paths.stateDir, "copy"); err == nil {
			t.Fatal("directory accepted as published marker")
		}
		t.Log("snapshot preserved; marker path is an invalid directory")
	} else {
		faultModelAbsent(t, paths.stateDir)
		t.Log("snapshot path removed on ordinary error return")
	}
	if problem.Message != wantMessage {
		t.Fatalf("error message=%q, want %q", problem.Message, wantMessage)
	}
	faultModelAbsent(t, lock)
	faultModelExpectCatalog(t, reader, wantRows)
	hit, err := m.isManagedStateCached(task.OutputStateID, p)
	faultModelMust(t, err)
	t.Logf("cache hit=%t Snapshot calls=%d CreateState calls=%d lock absent", hit, fs.snapshots, writes.calls)
	if hit != afterMetadata || fs.snapshots != 1 || writes.calls != 1 {
		t.Fatalf("cache hit=%t Snapshot calls=%d CreateState calls=%d", hit, fs.snapshots, writes.calls)
	}
}

func faultModelManagedTask(t *testing.T, m *PrepareService, p preparedRequest) (taskState, statePaths) {
	t.Helper()
	return faultModelTask(t, m, p, TaskInput{Kind: "image", ID: p.managed.Key})
}

func faultModelAttach(t *testing.T, m *PrepareService, p preparedRequest, target, source string) (instanceaccess.Operation, managedidentity.RuntimeBinding) {
	t.Helper()
	op, err := m.access.Assign(t.Context(), "fault-model-operation", target, source, p.managed.IdentityBinding)
	faultModelMust(t, err)
	b := managedidentity.RuntimeBinding{RuntimeRef: "fault-model-runtime", PhysicalIdentity: op.PhysicalIdentity, IdentityBinding: p.managed.IdentityBinding}
	faultModelMust(t, m.access.Attach(t.Context(), op, b))
	return op, b
}

func faultModelStateEntry(p preparedRequest, id string) store.StateCreate {
	return store.StateCreate{StateID: id, StateFingerprint: id, ImageID: p.effectiveImageID(), PrepareKind: "psql",
		PrepareArgsNormalized: p.argsNormalized, CreatedAt: "2026-01-01T00:00:00Z",
		LineageRef: p.managed.LineageRef, IdentityDigest: p.managed.IdentityDigest}
}

// TestFaultModelE3StateRegistration separates ordinary cleanup from a seeded
// pre-registration remnant (managed-database-identity-internals.md).
func TestFaultModelE3StateRegistration(t *testing.T) {
	t.Run("registration_error", func(t *testing.T) { faultModelPsqlBoundary(t, false) })
	t.Run("snapshot_seal_and_lock_without_state", func(t *testing.T) {
		m, p, db, fs, _ := managedExecutionFixture(t)
		fs.kind = "copy"
		task, paths := faultModelManagedTask(t, m, p)
		op, b := faultModelAttach(t, m, p, filepath.Join(m.stateStoreRoot, "jobs", "job-1", "runtime"), p.managed.Key)
		faultModelMust(t, m.access.RecordSeal(t.Context(), task.OutputStateID, op, b))
		probe := filepath.Join(paths.stateDir, "probe")
		lock := stateBuildLockPath(paths.stateDir, "copy")
		marker := stateBuildMarkerPath(paths.stateDir, "copy")
		faultModelWrite(t, probe, faultModelProbe)
		faultModelWrite(t, lock, "")
		writes := &faultModelStateStore{Store: m.store}
		m.store = writes
		reader := faultModelReadOnly(t, faultModelDBPath(t, db))
		hit, err := m.isManagedStateCached(task.OutputStateID, p)
		faultModelMust(t, err)
		if hit {
			t.Fatal("unregistered state found in cache")
		}
		ctx, cancel := context.WithTimeout(t.Context(), 175*time.Millisecond)
		defer cancel()
		start := time.Now()
		output, problem := m.executeStateTask(ctx, "job-1", p, task)
		elapsed := time.Since(start)
		t.Logf("observation=%s context=%v result=%q error=%+v Snapshot=%d CreateState=%d",
			elapsed, ctx.Err(), output, problem, len(fs.snapshotCalls), writes.calls)
		if !errors.Is(ctx.Err(), context.DeadlineExceeded) || output != "" || problem == nil || problem.Code != "cancelled" ||
			len(fs.snapshotCalls) != 0 || writes.calls != 0 {
			t.Fatal("lock wait progressed or did not return on deadline")
		}
		faultModelExpectCatalog(t, reader, faultModelRows{})
		faultModelMust(t, m.access.CheckSeal(t.Context(), task.OutputStateID, p.managed.IdentityBinding))
		faultModelRead(t, probe, faultModelProbe)
		faultModelRead(t, lock, "")
		faultModelAbsent(t, marker)
		t.Log("cache miss; seal, snapshot and lock preserved; marker absent")
	})
}

// TestFaultModelE4MissingMarker distinguishes a real marker write error from
// lookup of a saved managed psql state whose marker is absent.
func TestFaultModelE4MissingMarker(t *testing.T) {
	t.Run("marker_write_error", func(t *testing.T) { faultModelPsqlBoundary(t, true) })
	t.Run("persisted_state_without_marker", func(t *testing.T) {
		m, p, db, fs, _ := managedExecutionFixture(t)
		fs.kind = "copy"
		task, paths := faultModelManagedTask(t, m, p)
		op, b := faultModelAttach(t, m, p, filepath.Join(m.stateStoreRoot, "jobs", "job-1", "runtime"), p.managed.Key)
		faultModelMust(t, m.access.RecordSeal(t.Context(), task.OutputStateID, op, b))
		probe := filepath.Join(paths.stateDir, "probe")
		faultModelWrite(t, probe, faultModelProbe)
		faultModelMust(t, m.store.CreateState(t.Context(), faultModelStateEntry(p, task.OutputStateID)))
		path := faultModelDBPath(t, db)
		faultModelMust(t, db.Close())
		reopened := faultModelOpen(t, path)
		st, q := faultModelStores(t, reopened)
		secrets, err := instanceaccess.OpenSecrets(filepath.Join(m.stateStoreRoot, "secrets"))
		faultModelMust(t, err)
		t.Cleanup(func() { _ = secrets.Close() })
		var domain string
		faultModelMust(t, reopened.QueryRow("SELECT domain_ref FROM managed_store_format").Scan(&domain))
		access, err := instanceaccess.NewServiceWithPublicationPins(reopened, secrets, domain, q)
		faultModelMust(t, err)
		ids, err := managedidentity.NewService(st)
		faultModelMust(t, err)
		owner, err := managedidentity.NewOwner(ids, domain, strings.Repeat("b", 64))
		faultModelMust(t, err)
		writes := &faultModelStateStore{Store: st}
		fresh := newManagerWithDeps(t, writes, q, &testDeps{stateRoot: m.stateStoreRoot, statefs: fs})
		fresh.identity, fresh.access = owner, access
		faultModelMust(t, fresh.bindManagedRequest(t.Context(), &p, nil))
		hit, err := fresh.isManagedStateCached(task.OutputStateID, p)
		faultModelMust(t, err)
		if !hit {
			t.Fatal("valid managed psql state missed without a marker")
		}
		output, problem := fresh.executeStateTask(t.Context(), "job-1", p, task)
		if output != task.OutputStateID || problem != nil || len(fs.snapshotCalls) != 0 || writes.calls != 0 {
			t.Fatalf("cache result=%q error=%+v Snapshot=%d CreateState=%d", output, problem, len(fs.snapshotCalls), writes.calls)
		}
		faultModelExpectCatalog(t, faultModelReadOnly(t, path), faultModelRows{states: 1})
		faultModelAbsent(t, stateBuildMarkerPath(paths.stateDir, "copy"))
		faultModelRead(t, probe, faultModelProbe)
		t.Log("after reopening: hit=true, Snapshot=0, CreateState=0, seal accepted, snapshot unchanged, marker absent")
	})
}

// TestFaultModelE6RepeatedRecover reopens the same queue after two failures
// before enumeration, and checks that terminal work is executed only once.
func TestFaultModelE6RepeatedRecover(t *testing.T) {
	t.Run("psql_queue_reopen", func(t *testing.T) {
		ctx := t.Context()
		root := t.TempDir()
		path := filepath.Join(root, "state.db")
		db := faultModelOpen(t, path)
		_, q := faultModelStores(t, db)
		req := Request{PrepareKind: "psql", ImageID: "image-1", PsqlArgs: []string{"-c", "select 42"}}
		payload, err := json.Marshal(req)
		faultModelMust(t, err)
		job := queue.JobRecord{JobID: "original-job", Status: StatusQueued, PrepareKind: "psql", ImageID: req.ImageID,
			RequestJSON: strPtr(string(payload)), CreatedAt: "2026-01-01T00:00:00Z"}
		faultModelMust(t, q.CreateJob(ctx, job))
		faultModelMust(t, db.Close())
		fs := &fakeStateFS{}
		rt := &fakeRuntime{}
		psql := &fakePsqlRunner{}
		reader := faultModelReadOnly(t, path)
		for attempt := 1; attempt <= 2; attempt++ {
			db = faultModelOpen(t, path)
			st, q := faultModelStores(t, db)
			fault := &faultQueueStore{Store: q, listJobsByStatus: func(context.Context, []string) ([]queue.JobRecord, error) {
				return nil, errFaultModel
			}}
			m := newManagerWithDeps(t, st, fault, &testDeps{stateRoot: root, statefs: fs, runtime: rt, psql: psql})
			if err := m.Recover(ctx); !errors.Is(err, errFaultModel) {
				t.Fatalf("Recover %d: %v", attempt, err)
			}
			saved, found, err := q.GetJob(ctx, job.JobID)
			faultModelMust(t, err)
			if !found || saved.Status != StatusQueued || saved.ResultJSON != nil || len(fs.snapshotCalls) != 0 || len(rt.startCalls) != 0 || len(psql.runs) != 0 {
				t.Fatal("queue read failure advanced work")
			}
			t.Logf("Recover %d: injected queue read error; job=%s status=%s Snapshot=0 Start=0 SQL=0", attempt, saved.JobID, saved.Status)
			faultModelExpectCatalog(t, reader, faultModelRows{})
			faultModelMust(t, db.Close())
		}
		db = faultModelOpen(t, path)
		st, q := faultModelStores(t, db)
		writes := &faultModelStateStore{Store: st}
		m := newManagerWithDeps(t, writes, q, &testDeps{stateRoot: root, statefs: fs, runtime: rt, psql: psql})
		faultModelMust(t, m.Recover(ctx))
		result, ok := m.Get(job.JobID)
		if !ok || result.Status != StatusSucceeded || result.Result == nil || result.JobID != job.JobID {
			t.Fatalf("unexpected recovery result: found=%t status=%s result-present=%t", ok, result.Status, result.Result != nil)
		}
		faultModelExpectCatalog(t, reader, faultModelRows{states: 1, instances: 1, uses: 1})
		before, err := q.CountEvents(ctx, job.JobID)
		faultModelMust(t, err)
		faultModelMust(t, m.Recover(ctx))
		after, err := q.CountEvents(ctx, job.JobID)
		faultModelMust(t, err)
		again, ok := m.Get(job.JobID)
		t.Logf("Recover 3 and 4: job=%s status=%s Snapshot=%d CreateState=%d Start=%d SQL=%d events=%d/%d",
			job.JobID, result.Status, len(fs.snapshotCalls), writes.calls, len(rt.startCalls), len(psql.runs), before, after)
		if !ok || !reflect.DeepEqual(result, again) || before != after || len(fs.snapshotCalls) != 1 || writes.calls != 1 || len(rt.startCalls) != 1 || len(psql.runs) != 1 {
			t.Fatal("terminal Recover repeated work or changed result")
		}
		paths, err := resolveStatePaths(root, result.Result.ImageID, result.Result.StateID, fs)
		faultModelMust(t, err)
		faultModelMust(t, statefs.VerifyPublishedMarker(paths.stateDir, fs.Kind()))
		t.Log("terminal state marker preserved")
		faultModelExpectCatalog(t, reader, faultModelRows{states: 1, instances: 1, uses: 1})
	})
	t.Run("lb_pauses_once", func(t *testing.T) {
		db := faultModelOpen(t, filepath.Join(t.TempDir(), "state.db"))
		st, q := faultModelStores(t, db)
		job := queue.JobRecord{JobID: "interrupted-lb", Status: StatusRunning, PrepareKind: "lb", ImageID: "postgres:test", CreatedAt: "2026-01-01T00:00:00Z"}
		faultModelMust(t, q.CreateJob(t.Context(), job))
		fs := &fakeStateFS{}
		rt := &fakeRuntime{}
		m := newManagerWithDeps(t, st, q, &testDeps{statefs: fs, runtime: rt})
		lb := &fakeLiquibaseRunner{}
		m.liquibase = lb
		m.containerLiquibase = &LiquibaseContainerDeps{}
		faultModelMust(t, m.Recover(t.Context()))
		before, err := q.CountEvents(t.Context(), job.JobID)
		faultModelMust(t, err)
		faultModelMust(t, m.Recover(t.Context()))
		notes, err := q.CountEvents(t.Context(), job.JobID)
		faultModelMust(t, err)
		saved, found, err := q.GetJob(t.Context(), job.JobID)
		faultModelMust(t, err)
		t.Logf("lb job=%s status=%s events=%d/%d runtime starts=%d snapshot calls=%d fixture SQL=%d",
			saved.JobID, saved.Status, before, notes, len(rt.startCalls), len(fs.snapshotCalls), len(lb.runs))
		if !found || saved.Status != "recovery_required" || saved.ResultJSON != nil || before != 1 || notes != before ||
			len(rt.startCalls) != 0 || len(fs.snapshotCalls) != 0 || len(lb.runs) != 0 {
			t.Fatal("interrupted lb was not left paused")
		}
		faultModelExpectCatalog(t, db, faultModelRows{})
	})
}

// TestFaultModelE7ActivationIntent uses real catalog publication after an
// injected failure at the access service callback boundary.
func TestFaultModelE7ActivationIntent(t *testing.T) {
	ctx := t.Context()
	m, p, db, _, _ := managedExecutionFixture(t)
	task, paths := faultModelManagedTask(t, m, p)
	stateID := task.OutputStateID
	faultModelWrite(t, filepath.Join(paths.stateDir, "probe"), faultModelProbe)
	faultModelWrite(t, stateBuildMarkerPath(paths.stateDir, "copy"), "ok")
	op, b := faultModelAttach(t, m, p, filepath.Join(m.stateStoreRoot, "jobs", "job-1", "runtime"), stateID)
	faultModelMust(t, m.access.RecordSeal(ctx, stateID, op, b))
	faultModelMust(t, m.store.CreateState(ctx, faultModelStateEntry(p, stateID)))
	path := faultModelDBPath(t, db)
	reader := faultModelReadOnly(t, path)
	const instanceID = "fault-model-instance"
	var stage string
	assertStage := func(want string) {
		t.Helper()
		err := reader.QueryRow("SELECT stage FROM instance_access WHERE instance_ref=?", instanceID).Scan(&stage)
		if want == "" {
			if !errors.Is(err, sql.ErrNoRows) {
				t.Fatalf("expected no access intent: %v", err)
			}
			t.Log("instance_access absent")
			return
		}
		faultModelMust(t, err)
		t.Logf("instance_access=%s", stage)
		if stage != want {
			t.Fatalf("stage=%s, want %s", stage, want)
		}
	}
	assertOperation := func() {
		t.Helper()
		var physical, runtimeRef, operationStage string
		faultModelMust(t, reader.QueryRow(`SELECT physical_identity,runtime_ref,stage
			FROM managed_runtime_operations WHERE operation_ref=?`, op.Ref).Scan(&physical, &runtimeRef, &operationStage))
		if physical != b.PhysicalIdentity || runtimeRef != b.RuntimeRef || operationStage != "running" {
			t.Fatal("fixture operation binding changed")
		}
	}
	assertStage("")
	assertOperation()
	faultModelExpectCatalog(t, reader, faultModelRows{states: 1})
	var originalSecret string
	napply := 0
	apply := func(s instanceaccess.Secret) error {
		napply++
		if napply == 1 {
			originalSecret = s.Password
		} else if originalSecret != s.Password {
			t.Fatal("activation changed the secret")
		}
		return nil
	}
	err := m.access.Activate(ctx, instanceID, b, apply, func() error { assertStage("verified"); return errFaultModel })
	if err == nil {
		t.Fatal("publication error was lost")
	}
	t.Logf("injected publish error classified as %v", err)
	assertStage("verified")
	assertOperation()
	faultModelExpectCatalog(t, reader, faultModelRows{states: 1})
	faultModelMust(t, m.access.CheckSeal(ctx, stateID, p.managed.IdentityBinding))
	faultModelRead(t, filepath.Join(paths.stateDir, "probe"), faultModelProbe)
	faultModelMust(t, statefs.VerifyPublishedMarker(paths.stateDir, "copy"))
	faultModelMust(t, db.Close())
	db = faultModelOpen(t, path)
	st, q := faultModelStores(t, db)
	var domain string
	faultModelMust(t, db.QueryRow("SELECT domain_ref FROM managed_store_format").Scan(&domain))
	secrets, err := instanceaccess.OpenSecrets(filepath.Join(m.stateStoreRoot, "secrets"))
	faultModelMust(t, err)
	t.Cleanup(func() { _ = secrets.Close() })
	access, err := instanceaccess.NewServiceWithPublicationPins(db, secrets, domain, q)
	faultModelMust(t, err)
	intent, saved, err := access.ResumePublication(ctx, instanceID)
	faultModelMust(t, err)
	if intent.RuntimeBinding != b || saved.Ref != op.Ref || saved.PhysicalIdentity != op.PhysicalIdentity || saved.Target != op.Target {
		t.Fatal("reopened service adopted a different physical operation")
	}
	t.Logf("ResumePublication: operation=%s runtime=%s physical binding unchanged", saved.Ref, b.RuntimeRef)
	active := store.InstanceStatusActive
	entry := store.InstanceCreate{InstanceID: instanceID, StateID: stateID, ImageID: p.effectiveImageID(),
		CreatedAt: "2026-01-01T00:00:01Z", RuntimeID: &b.RuntimeRef, RuntimeDir: &op.Target, Status: &active}
	faultModelMust(t, access.Activate(ctx, instanceID, b, apply, func() error { return st.CreateInstance(ctx, entry) }))
	assertStage("verified")
	assertOperation()
	faultModelExpectCatalog(t, reader, faultModelRows{states: 1, instances: 1, uses: 1})
	got, ok, err := st.GetInstance(ctx, instanceID)
	faultModelMust(t, err)
	if !ok || got.StateID != stateID || got.RuntimeID == nil || *got.RuntimeID != b.RuntimeRef || napply != 2 {
		t.Fatal("publication did not preserve the exact instance binding")
	}
	faultModelMust(t, access.CheckSeal(ctx, stateID, p.managed.IdentityBinding))
	faultModelRead(t, filepath.Join(paths.stateDir, "probe"), faultModelProbe)
	faultModelMust(t, statefs.VerifyPublishedMarker(paths.stateDir, "copy"))
	t.Log("one instance created, use_count incremented once, state bytes/marker/seal retained")
}

// TestFaultModelE8CleanupPreservesSnapshot checks actual copy ownership on
// disk while the runtime's Stop response remains a fixture.
func TestFaultModelE8CleanupPreservesSnapshot(t *testing.T) {
	ctx := t.Context()
	m, p, db, _, _ := managedExecutionFixture(t)
	fs := statefs.NewManager(statefs.Options{Backend: "copy", StateStoreRoot: m.stateStoreRoot})
	m.statefs = fs
	rt := &fakeRuntime{stopErr: errFaultModel}
	m.runtime = rt
	task, paths := faultModelManagedTask(t, m, p)
	source := filepath.Join(m.stateStoreRoot, "source")
	target := filepath.Join(m.stateStoreRoot, "jobs", "job-1", "runtime")
	faultModelWrite(t, filepath.Join(source, "probe"), faultModelProbe)
	faultModelMust(t, fs.Snapshot(ctx, source, paths.stateDir))
	faultModelMust(t, writeStateBuildMarker(paths.stateDir, fs.Kind()))
	op, b := faultModelAttach(t, m, p, target, task.OutputStateID)
	faultModelMust(t, m.access.RecordSeal(ctx, task.OutputStateID, op, b))
	faultModelMust(t, m.store.CreateState(ctx, faultModelStateEntry(p, task.OutputStateID)))
	clone, err := fs.Clone(ctx, paths.stateDir, target)
	faultModelMust(t, err)
	faultModelRead(t, filepath.Join(clone.MountDir, "probe"), faultModelProbe)
	faultModelWrite(t, filepath.Join(clone.MountDir, "probe"), "43\n")
	runner := &jobRunner{rt: &jobRuntime{instance: engineRuntime.Instance{ID: b.RuntimeRef, Binding: b}, operation: op,
		dataDir: clone.MountDir, runtimeDir: target, cleanup: clone.Cleanup}}
	assertSnapshot := func() {
		t.Helper()
		faultModelExpectCatalog(t, db, faultModelRows{states: 1})
		faultModelMust(t, m.access.CheckSeal(ctx, task.OutputStateID, p.managed.IdentityBinding))
		faultModelMust(t, statefs.VerifyPublishedMarker(paths.stateDir, fs.Kind()))
		faultModelRead(t, filepath.Join(paths.stateDir, "probe"), faultModelProbe)
	}
	assertStage := func(want string) {
		t.Helper()
		var stage string
		faultModelMust(t, db.QueryRow("SELECT stage FROM managed_runtime_operations WHERE operation_ref=?", op.Ref).Scan(&stage))
		if stage != want {
			t.Fatalf("operation stage=%s, want %s", stage, want)
		}
	}
	assertStage("running")
	assertSnapshot()
	if err := m.cleanupRuntime(ctx, runner); !errors.Is(err, errFaultModel) || runner.getRuntime() == nil {
		t.Fatalf("uncertain Stop discarded ownership or hid the error: %v", err)
	}
	assertStage("retired") // The fence precedes Stop, even if Stop returns an error.
	faultModelRead(t, filepath.Join(clone.MountDir, "probe"), "43\n")
	assertSnapshot()
	t.Log("Stop failed: operation retired, clone retained, snapshot/marker/seal unchanged")
	rt.stopErr = nil
	faultModelMust(t, m.cleanupRuntime(ctx, runner))
	faultModelAbsent(t, target)
	assertStage("retired")
	assertSnapshot()
	replacement, err := fs.Clone(ctx, paths.stateDir, filepath.Join(m.stateStoreRoot, "replacement"))
	faultModelMust(t, err)
	faultModelRead(t, filepath.Join(replacement.MountDir, "probe"), faultModelProbe)
	if runner.getRuntime() != nil || len(rt.stopCalls) != 2 {
		t.Fatal("expected two Stop calls and released runner")
	}
	t.Log("Stop succeeded: clone removed, snapshot/marker/seal unchanged, new clone contains 42")
}
