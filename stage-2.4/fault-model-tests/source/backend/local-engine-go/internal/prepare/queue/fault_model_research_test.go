package queue_test

import (
	"database/sql"
	"errors"
	"net/url"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"github.com/sqlrs/engine-local/internal/prepare/queue"
	"github.com/sqlrs/engine-local/internal/statefs"
	enginestore "github.com/sqlrs/engine-local/internal/store"
)

type faultModelPublicationRows struct {
	states, executionBindings, adapterBindings, evidence, decisions, links, instances int
	task, phase, resolution, cursorKind, cursorID                                     string
	position                                                                          int
}

func readFaultModelPublication(t *testing.T, db *sql.DB, session queue.LiquibaseSessionRecord, state string) faultModelPublicationRows {
	t.Helper()
	var got faultModelPublicationRows
	err := db.QueryRowContext(t.Context(), `SELECT
		(SELECT count(*) FROM states WHERE state_id=?1),
		(SELECT count(*) FROM prepare_state_bindings WHERE state_id=?1),
		(SELECT count(*) FROM liquibase_state_bindings WHERE state_id=?1),
		(SELECT count(*) FROM prepare_attempt_evidence WHERE job_id=?2 AND task_id='execute' AND kind='publication'),
		(SELECT count(*) FROM prepare_attempt_decisions WHERE job_id=?2 AND task_id='execute' AND choice='publish_original'),
		(SELECT count(*) FROM prepare_decision_evidence l JOIN prepare_attempt_decisions d USING(decision_id)
			WHERE d.job_id=?2 AND d.task_id='execute' AND d.choice='publish_original'),
		(SELECT count(*) FROM instances),
		t.status,a.phase,coalesce(a.resolution,''),
		CASE WHEN s.cursor_state_id IS NULL THEN 'image' ELSE 'state' END,
		coalesce(s.cursor_state_id,s.cursor_image_id),s.cursor_position
		FROM prepare_liquibase_sessions s
		JOIN prepare_tasks t ON t.job_id=s.job_id AND t.task_id='execute'
		JOIN prepare_step_attempts a ON a.job_id=t.job_id AND a.task_id=t.task_id AND a.attempt_no=1
		WHERE s.session_id=?3`, state, session.JobID, session.SessionID).
		Scan(&got.states, &got.executionBindings, &got.adapterBindings, &got.evidence, &got.decisions, &got.links, &got.instances,
			&got.task, &got.phase, &got.resolution, &got.cursorKind, &got.cursorID, &got.position)
	if err != nil {
		t.Fatal(err)
	}
	return got
}

// TestFaultModelE5LiquibasePublicationRollback exercises the checkpoint
// transaction rather than a capture-prune or instance-handoff transaction.
func TestFaultModelE5LiquibasePublicationRollback(t *testing.T) {
	ctx := t.Context()
	db, q, session, binding := mainPathSessionJournal(t)
	inv, err := q.PlanLiquibaseSessionInvocation(ctx, session, "execute", binding, mainPathInvocationPlan("fault-model-step"))
	handoffCheck(t, err)
	handoffCheck(t, q.RequestLiquibaseSessionExec(ctx, session, inv, mainPathJournalUTC))
	complete, err := q.CompleteLiquibaseSessionInvocation(ctx, session, inv, queue.LiquibaseInvocationCompletion{
		ExitCode: 0, ManifestDigest: "sha256:" + strings.Repeat("e", 64), ManifestBytes: 500}, mainPathJournalUTC)
	handoffCheck(t, err)
	quiet, err := q.RecordLiquibaseSessionDBStopped(ctx, session, inv, "sqlrs-db-main-path", strings.Repeat("d", 64), mainPathJournalUTC)
	handoffCheck(t, err)
	job, found, err := q.GetJob(ctx, session.JobID)
	handoffCheck(t, err)
	if !found {
		t.Fatal("missing job")
	}
	state := strings.Repeat("2", 64)
	entry := enginestore.StateCreate{StateID: state, StateFingerprint: state, ImageID: job.ResolvedImageID, PrepareKind: "lb",
		PrepareArgsNormalized: "fixture update-count", CreatedAt: mainPathJournalUTC, LineageRef: job.LineageRef,
		IdentityDigest: job.IdentityDigest, LiquibaseExecutionFingerprint: session.ExecutionFingerprint}
	dir := t.TempDir()
	probe := filepath.Join(dir, "probe")
	marker := statefs.PublishedMarkerPath(dir, "copy")
	handoffCheck(t, os.WriteFile(probe, []byte("42\n"), 0600))
	handoffCheck(t, os.WriteFile(marker, []byte("ok"), 0600))
	assertFiles := func() {
		t.Helper()
		handoffCheck(t, statefs.VerifyPublishedMarker(dir, "copy"))
		data, err := os.ReadFile(probe)
		handoffCheck(t, err)
		if string(data) != "42\n" {
			t.Fatal("snapshot bytes changed")
		}
	}
	var path string
	handoffCheck(t, db.QueryRow("SELECT file FROM pragma_database_list WHERE name='main'").Scan(&path))
	u := url.URL{Scheme: "file", Path: path, RawQuery: "mode=ro"}
	reader, err := sql.Open("sqlite", u.String())
	handoffCheck(t, err)
	t.Cleanup(func() { _ = reader.Close() })
	before := readFaultModelPublication(t, reader, session, state)
	t.Logf("before: %+v", before)
	if before != (faultModelPublicationRows{task: "running", phase: "exec_completed", cursorKind: "image", cursorID: session.StartID}) {
		t.Fatalf("unexpected preparation before publication: %+v", before)
	}
	beforeRows := mainPathJournalRows(t, reader)
	assertFiles()
	// Raise at the final write, after the catalog, evidence and attempt updates.
	_, err = db.ExecContext(ctx, `CREATE TRIGGER fault_model_refuse_cursor BEFORE UPDATE OF cursor_position ON prepare_liquibase_sessions
		WHEN NEW.cursor_position > OLD.cursor_position
		BEGIN SELECT RAISE(ABORT,'fault model cursor write'); END`)
	handoffCheck(t, err)
	publish := func() error {
		return q.PublishLiquibaseSessionState(ctx, session, inv, entry, dir, "copy", complete, quiet, mainPathJournalUTC)
	}
	if err := publish(); !errors.Is(err, queue.ErrCommonAttempt) {
		t.Fatalf("expected failure at cursor write, got %v", err)
	} else {
		t.Logf("injected final UPDATE failed: %v", err)
	}
	after := readFaultModelPublication(t, reader, session, state)
	if after != before || !reflect.DeepEqual(beforeRows, mainPathJournalRows(t, reader)) {
		t.Fatalf("rollback changed journal: before=%+v after=%+v", before, after)
	}
	assertFiles()
	t.Logf("rolled back: %+v; snapshot and marker unchanged", after)
	_, err = db.ExecContext(ctx, "DROP TRIGGER fault_model_refuse_cursor")
	handoffCheck(t, err)
	handoffCheck(t, publish())
	committed := readFaultModelPublication(t, reader, session, state)
	want := faultModelPublicationRows{states: 1, executionBindings: 1, adapterBindings: 1, evidence: 1, decisions: 1, links: 3,
		task: "succeeded", phase: "closed", resolution: "published", cursorKind: "state", cursorID: state, position: 1}
	if committed != want {
		t.Fatalf("explicit publication retry got %+v, want %+v", committed, want)
	}
	committedRows := mainPathJournalRows(t, reader)
	handoffCheck(t, publish())
	if replay := readFaultModelPublication(t, reader, session, state); replay != committed ||
		!reflect.DeepEqual(committedRows, mainPathJournalRows(t, reader)) {
		t.Fatalf("replayed publication changed journal: %+v", replay)
	}
	assertFiles()
	t.Logf("retry and replay: %+v; one cursor advance; original snapshot and marker retained", committed)
}
