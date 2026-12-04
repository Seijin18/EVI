"""Postgres session persistence (MVP)."""

import json
import os
import threading
from datetime import datetime, timezone
from contextlib import contextmanager
from typing import Any, Dict, List

import psycopg2
import psycopg2.errors
import psycopg2.extras
from psycopg2.extras import RealDictCursor

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://evi:evi@postgres:5432/evidb",
)

_init_lock = threading.Lock()
_db_initialized = False


def init_db() -> None:
    global _db_initialized
    if _db_initialized:
        return
    with _init_lock:
        if _db_initialized:
            return
        _run_migrations()
        backfill_name_source()
        _db_initialized = True


def backfill_name_source() -> int:
    """Mark names that predate ``name_source`` (idempotent; returns rows touched).

    The two historical writers (``set_whatsapp_contact_name`` and the vCard import)
    left the same trace: ``display_name`` plus the old pushName as an alias, so they
    are NOT distinguishable in stored data. Conservative choice: every existing
    ``display_name`` becomes ``user`` and is never overwritten by the address-book
    sync. From now on the vCard import / sync write ``vcard`` / ``agenda`` explicitly.
    """
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE whatsapp_contacts SET name_source = 'user' "
                "WHERE name_source IS NULL AND COALESCE(TRIM(display_name), '') <> ''"
            )
            n = cur.rowcount
        conn.commit()
    return n


def _run_migrations() -> None:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS messages (
                    id SERIAL PRIMARY KEY,
                    session_id VARCHAR(128) NOT NULL,
                    role VARCHAR(32) NOT NULL,
                    content TEXT NOT NULL,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_messages_session
                    ON messages(session_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS pending_commitments (
                    id SERIAL PRIMARY KEY,
                    source VARCHAR(32) NOT NULL DEFAULT 'whatsapp',
                    source_id VARCHAR(128) NOT NULL,
                    type VARCHAR(16) NOT NULL,
                    title TEXT NOT NULL,
                    event_date DATE,
                    event_time VARCHAR(8),
                    due_date DATE,
                    priority VARCHAR(16) NOT NULL DEFAULT 'normal',
                    status VARCHAR(16) NOT NULL DEFAULT 'pending',
                    raw_text TEXT,
                    notified_at TIMESTAMPTZ,
                    created_at TIMESTAMPTZ DEFAULT NOW(),
                    UNIQUE(source, source_id)
                );
                CREATE INDEX IF NOT EXISTS idx_pending_status
                    ON pending_commitments(status, created_at DESC);
                ALTER TABLE pending_commitments
                    ADD COLUMN IF NOT EXISTS source_chat VARCHAR(128);
                ALTER TABLE pending_commitments
                    ADD COLUMN IF NOT EXISTS source_label VARCHAR(128);
                ALTER TABLE pending_commitments
                    ADD COLUMN IF NOT EXISTS confirmed_at TIMESTAMPTZ;
                ALTER TABLE pending_commitments
                    ADD COLUMN IF NOT EXISTS confirmed_via VARCHAR(32);
                ALTER TABLE pending_commitments
                    ADD COLUMN IF NOT EXISTS next_eval_at TIMESTAMPTZ;
                ALTER TABLE pending_commitments
                    ADD COLUMN IF NOT EXISTS eval_attempts INT NOT NULL DEFAULT 0;
                ALTER TABLE pending_commitments
                    ADD COLUMN IF NOT EXISTS msg_ts TIMESTAMPTZ;
                ALTER TABLE pending_commitments
                    ADD COLUMN IF NOT EXISTS last_swept_at TIMESTAMPTZ;
                CREATE TABLE IF NOT EXISTS session_tool_snapshots (
                    id SERIAL PRIMARY KEY,
                    session_id VARCHAR(128) NOT NULL,
                    tool_name VARCHAR(64) NOT NULL,
                    payload JSONB NOT NULL,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_session_tool_snapshots
                    ON session_tool_snapshots(session_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS whatsapp_contacts (
                    jid VARCHAR(128) PRIMARY KEY,
                    whatsapp_label VARCHAR(256),
                    display_name VARCHAR(256),
                    aliases JSONB NOT NULL DEFAULT '[]'::jsonb,
                    phone VARCHAR(32),
                    notes TEXT,
                    created_at TIMESTAMPTZ DEFAULT NOW(),
                    updated_at TIMESTAMPTZ DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_whatsapp_contacts_display
                    ON whatsapp_contacts(display_name);
                ALTER TABLE whatsapp_contacts
                    ADD COLUMN IF NOT EXISTS name_source text;
                ALTER TABLE whatsapp_contacts
                    ADD COLUMN IF NOT EXISTS name_prompt_ignored_until timestamptz;
                ALTER TABLE whatsapp_contacts
                    ADD COLUMN IF NOT EXISTS kind text,
                    ADD COLUMN IF NOT EXISTS phone_e164 text,
                    ADD COLUMN IF NOT EXISTS name_norm text,
                    ADD COLUMN IF NOT EXISTS dup_of text;
                DO $$ BEGIN
                    ALTER TABLE whatsapp_contacts ADD CONSTRAINT whatsapp_contacts_kind_check
                        CHECK (kind IS NULL OR kind IN ('person','group','lid','other'));
                EXCEPTION WHEN duplicate_object THEN NULL; END $$;
                -- New columns are NULL until the data migration fills them, so this
                -- never fails on a database that already holds duplicate numbers.
                CREATE UNIQUE INDEX IF NOT EXISTS ux_whatsapp_contacts_phone_e164
                    ON whatsapp_contacts(phone_e164)
                    WHERE kind = 'person' AND phone_e164 IS NOT NULL;
                CREATE INDEX IF NOT EXISTS idx_whatsapp_contacts_dup_of
                    ON whatsapp_contacts(dup_of) WHERE dup_of IS NOT NULL;
                CREATE TABLE IF NOT EXISTS turn_log (
                    id BIGSERIAL PRIMARY KEY,
                    ts TIMESTAMPTZ NOT NULL DEFAULT now(),
                    session_id VARCHAR(128) NOT NULL,
                    channel VARCHAR(16) NOT NULL,
                    user_text TEXT NOT NULL,
                    reply_text TEXT,
                    tools JSONB NOT NULL DEFAULT '[]'::jsonb,
                    latency_ms INTEGER,
                    llm_calls INTEGER,
                    error TEXT,
                    is_test BOOLEAN NOT NULL DEFAULT false,
                    feedback VARCHAR(8),
                    feedback_note TEXT,
                    signals JSONB NOT NULL DEFAULT '{}'::jsonb
                );
                ALTER TABLE turn_log ADD COLUMN IF NOT EXISTS tokens_in INTEGER;
                ALTER TABLE turn_log ADD COLUMN IF NOT EXISTS tokens_out INTEGER;
                ALTER TABLE turn_log ADD COLUMN IF NOT EXISTS input_kind VARCHAR(8) NOT NULL DEFAULT 'text';
                ALTER TABLE turn_log ADD COLUMN IF NOT EXISTS validation JSONB;
                ALTER TABLE turn_log ADD COLUMN IF NOT EXISTS judge JSONB;
                ALTER TABLE turn_log ADD COLUMN IF NOT EXISTS tg_message_id BIGINT;
                CREATE INDEX IF NOT EXISTS turn_log_tg_message
                    ON turn_log (session_id, tg_message_id) WHERE tg_message_id IS NOT NULL;
                CREATE INDEX IF NOT EXISTS turn_log_ts ON turn_log (ts);
                CREATE INDEX IF NOT EXISTS turn_log_session
                    ON turn_log (session_id, ts);
                CREATE TABLE IF NOT EXISTS probe_log (
                    id BIGSERIAL PRIMARY KEY,
                    day DATE NOT NULL,
                    check_name VARCHAR(64) NOT NULL,
                    ok BOOLEAN NOT NULL,
                    reason VARCHAR(256),
                    ms INTEGER,
                    ts TIMESTAMPTZ NOT NULL DEFAULT now(),
                    notified BOOLEAN NOT NULL DEFAULT false
                );
                CREATE INDEX IF NOT EXISTS probe_log_day_check
                    ON probe_log (day, check_name);
                CREATE TABLE IF NOT EXISTS probe_notified (
                    day DATE NOT NULL,
                    check_name VARCHAR(64) NOT NULL,
                    PRIMARY KEY (day, check_name)
                );
                CREATE TABLE IF NOT EXISTS source_status (
                    source TEXT PRIMARY KEY,
                    ok BOOLEAN NOT NULL,
                    reason TEXT,
                    down_since TIMESTAMPTZ,
                    checked_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                CREATE TABLE IF NOT EXISTS briefing_log (
                    id SERIAL PRIMARY KEY,
                    day DATE NOT NULL,
                    kind VARCHAR(16) NOT NULL,
                    sent_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    ok BOOLEAN NOT NULL,
                    sections JSONB NOT NULL,
                    replied_at TIMESTAMPTZ,
                    UNIQUE (day, kind)
                );
                ALTER TABLE briefing_log ADD COLUMN IF NOT EXISTS feedback TEXT;
                CREATE TABLE IF NOT EXISTS reminders (
                    id SERIAL PRIMARY KEY,
                    text TEXT NOT NULL,
                    due_at TIMESTAMPTZ NOT NULL,
                    repeat VARCHAR(16),
                    status VARCHAR(16) NOT NULL DEFAULT 'pending',
                    chat_id VARCHAR(64) NOT NULL,
                    created_from VARCHAR(16) NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    claimed_at TIMESTAMPTZ,
                    fired_at TIMESTAMPTZ,
                    drift_s INTEGER
                );
                CREATE INDEX IF NOT EXISTS reminders_due
                    ON reminders (status, due_at);
                ALTER TABLE reminders ADD COLUMN IF NOT EXISTS anchor_day SMALLINT;
                ALTER TABLE reminders ADD COLUMN IF NOT EXISTS snooze_until TIMESTAMPTZ;
                CREATE TABLE IF NOT EXISTS reminder_fires (
                    id SERIAL PRIMARY KEY,
                    reminder_id INTEGER NOT NULL,
                    due_at TIMESTAMPTZ NOT NULL,
                    fired_at TIMESTAMPTZ NOT NULL,
                    drift_s INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS reminder_fires_fired_at
                    ON reminder_fires (fired_at);
                CREATE TABLE IF NOT EXISTS scheduled_tasks (
                    id SERIAL PRIMARY KEY,
                    title TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    next_at TIMESTAMPTZ NOT NULL,
                    repeat VARCHAR(16),
                    active BOOLEAN NOT NULL DEFAULT TRUE,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    last_run_at TIMESTAMPTZ,
                    last_status TEXT,
                    runs_day DATE,
                    runs_today INTEGER NOT NULL DEFAULT 0
                );
                ALTER TABLE scheduled_tasks ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ;
                CREATE INDEX IF NOT EXISTS scheduled_tasks_due
                    ON scheduled_tasks (active, next_at);
                CREATE TABLE IF NOT EXISTS wa_conversation_state (
                    jid VARCHAR(128) PRIMARY KEY,
                    last_in_at TIMESTAMPTZ,
                    last_in_preview TEXT,
                    last_in_id VARCHAR(128),
                    last_out_at TIMESTAMPTZ,
                    acknowledged_at TIMESTAMPTZ,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                ALTER TABLE wa_conversation_state ADD COLUMN IF NOT EXISTS last_out_preview TEXT;
                ALTER TABLE wa_conversation_state ADD COLUMN IF NOT EXISTS judge_in_id TEXT;
                ALTER TABLE wa_conversation_state ADD COLUMN IF NOT EXISTS judge_needs_reply BOOLEAN;
                ALTER TABLE wa_conversation_state ADD COLUMN IF NOT EXISTS judge_at TIMESTAMPTZ;
                CREATE TABLE IF NOT EXISTS awaiting_dismissed (
                    jid TEXT NOT NULL,
                    out_at TIMESTAMPTZ NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    PRIMARY KEY (jid, out_at)
                );
                CREATE TABLE IF NOT EXISTS wa_jid_alias (
                    lid TEXT PRIMARY KEY,
                    phone_jid TEXT NOT NULL,
                    seen_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                CREATE TABLE IF NOT EXISTS contact_policy (
                    jid TEXT PRIMARY KEY,
                    kind TEXT NOT NULL CHECK (kind IN ('direct', 'group')),
                    ingest BOOLEAN NOT NULL,
                    send BOOLEAN NOT NULL,
                    label TEXT,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_by TEXT
                );
                ALTER TABLE contact_policy ADD COLUMN IF NOT EXISTS purged_at TIMESTAMPTZ;
                CREATE TABLE IF NOT EXISTS study_sessions (
                    key TEXT PRIMARY KEY,
                    date DATE NOT NULL,
                    start_time TIME,
                    end_time TIME,
                    discipline TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'aula',
                    description TEXT,
                    location TEXT,
                    status TEXT NOT NULL DEFAULT 'draft'
                        CHECK (status IN ('draft', 'published', 'removed')),
                    event_id TEXT,
                    calendar_id TEXT,
                    row_hash TEXT,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                CREATE INDEX IF NOT EXISTS study_sessions_date ON study_sessions (date);
                CREATE TABLE IF NOT EXISTS study_material (
                    id BIGSERIAL PRIMARY KEY,
                    session_key TEXT,
                    discipline TEXT,
                    kind TEXT NOT NULL
                        CHECK (kind IN ('aula', 'leitura', 'plano', 'enunciado', 'anotacao')),
                    path TEXT NOT NULL,
                    sha256 TEXT NOT NULL UNIQUE,
                    size_bytes BIGINT,
                    source TEXT,
                    indexed TEXT NOT NULL DEFAULT 'pendente'
                        CHECK (indexed IN ('pendente', 'indexado', 'sem_indice')),
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                CREATE INDEX IF NOT EXISTS study_material_session ON study_material (session_key);
                CREATE TABLE IF NOT EXISTS study_reminders (
                    session_key TEXT NOT NULL,
                    tag TEXT NOT NULL,
                    reminder_id INTEGER,
                    PRIMARY KEY (session_key, tag)
                );
                CREATE TABLE IF NOT EXISTS study_pending (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    payload JSONB NOT NULL,
                    chat_id TEXT NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                    expires_at TIMESTAMPTZ NOT NULL,
                    consumed_at TIMESTAMPTZ
                );
                """
            )
        conn.commit()


def reset_db_init_for_tests() -> None:
    """Allow tests to re-run migrations."""
    global _db_initialized
    with _init_lock:
        _db_initialized = False


@contextmanager
def _conn():
    try:
        conn = psycopg2.connect(DATABASE_URL, connect_timeout=5)
    except psycopg2.OperationalError:
        # One retry: a connect that stalls right after Postgres/Docker is busy (cold stack,
        # sim container swap) must not turn into a swallowed soft-fail that drops a write.
        conn = psycopg2.connect(DATABASE_URL, connect_timeout=5)
    try:
        yield conn
    finally:
        conn.close()


def save_message(session_id: str, role: str, content: str) -> None:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO messages (session_id, role, content) VALUES (%s, %s, %s)",
                (session_id, role, content),
            )
        conn.commit()


def load_recent_messages(session_id: str, limit: int = 16) -> List[Dict[str, Any]]:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT role, content, created_at
                FROM messages
                WHERE session_id = %s
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (session_id, limit),
            )
            rows = cur.fetchall()
    rows.reverse()
    return [dict(r) for r in rows]


def insert_pending_commitment(
    *,
    source: str,
    source_id: str,
    ctype: str,
    title: str,
    event_date: str | None = None,
    event_time: str | None = None,
    due_date: str | None = None,
    priority: str = "normal",
    raw_text: str = "",
    source_chat: str = "",
    source_label: str = "",
    status: str = "pending",
    next_eval_at: Any = None,
    msg_ts: Any = None,
) -> int | None:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO pending_commitments (
                    source, source_id, type, title,
                    event_date, event_time, due_date,
                    priority, raw_text, source_chat, source_label, status,
                    next_eval_at, msg_ts
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (source, source_id) DO NOTHING
                RETURNING id
                """,
                (
                    source,
                    source_id,
                    ctype,
                    title,
                    event_date or None,
                    event_time or None,
                    due_date or None,
                    priority,
                    raw_text[:2000] if raw_text else None,
                    source_chat or None,
                    source_label or None,
                    status,
                    next_eval_at,
                    msg_ts,
                ),
            )
            row = cur.fetchone()
        conn.commit()
    return row[0] if row else None


# --- promise evaluation queue (evi-promise-context): the row is the queue --------
# status='needs_eval' rows are invisible to every listing (they filter on 'pending').

def list_promises_to_evaluate(now: Any, limit: int = 10) -> List[Dict[str, Any]]:
    """needs_eval promises whose next_eval_at is due (oldest first)."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, source_id, title, due_date::text, raw_text, source_chat,
                       msg_ts, next_eval_at, eval_attempts, created_at
                FROM pending_commitments
                WHERE status = 'needs_eval' AND type <> 'task' AND next_eval_at <= %s
                ORDER BY next_eval_at ASC, id ASC
                LIMIT %s
                """,
                (now, limit),
            )
            return [dict(r) for r in cur.fetchall()]


def list_stale_needs_eval(cutoff: Any, limit: int = 100) -> List[Dict[str, Any]]:
    """needs_eval promises whose message is older than `cutoff` (48 h fallback)."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, title, due_date::text, msg_ts, created_at
                FROM pending_commitments
                WHERE status = 'needs_eval' AND type <> 'task'
                  AND COALESCE(msg_ts, created_at) < %s
                ORDER BY id ASC
                LIMIT %s
                """,
                (cutoff, limit),
            )
            return [dict(r) for r in cur.fetchall()]


def finish_promise_evaluation(
    commitment_id: int,
    new_status: str,
    title: str | None = None,
    due_date: str | None = None,
    *,
    clear_due: bool = False,
    clear_event: bool = False,
    confirmed_via: str | None = None,
) -> bool:
    """Leave needs_eval: set the final status (+ title/due when given). Only from needs_eval.

    clear_due NULLs due_date (a past due would hide the row from listings);
    confirmed_via marks automatic outcomes (e.g. 'auto-eval' for LLM rejections).
    """
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE pending_commitments
                SET status = %s,
                    title = COALESCE(%s, title),
                    due_date = CASE WHEN %s THEN NULL ELSE COALESCE(%s, due_date) END,
                    event_date = CASE WHEN %s THEN NULL ELSE event_date END,
                    confirmed_via = COALESCE(%s, confirmed_via),
                    next_eval_at = NULL
                WHERE id = %s AND status = 'needs_eval'
                """,
                (new_status, title or None, clear_due, due_date or None, clear_event,
                 confirmed_via, commitment_id),
            )
            ok = cur.rowcount > 0
        conn.commit()
    return ok


def release_needs_eval(today: str | None = None) -> int:
    """Release every needs_eval row to 'pending' (promise context turned off).

    A due_date before `today` (YYYY-MM-DD) is cleared so the row is not hidden.
    Returns the number of rows released.
    """
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE pending_commitments
                SET status = 'pending', next_eval_at = NULL,
                    due_date = CASE WHEN due_date < COALESCE(%s::date, CURRENT_DATE)
                                    THEN NULL ELSE due_date END
                WHERE status = 'needs_eval' AND type <> 'task'
                """,
                (today,),
            )
            n = cur.rowcount
        conn.commit()
    return n


# --- task judge queue (evi-extraction-precision): same needs_eval rows, type='task' ----

def list_tasks_to_evaluate(now: Any, limit: int = 3) -> List[Dict[str, Any]]:
    """needs_eval tasks whose next_eval_at is due (oldest first)."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, source_id, title, event_date::text, due_date::text, raw_text,
                       source_chat, source_label, msg_ts, next_eval_at, eval_attempts, created_at
                FROM pending_commitments
                WHERE status = 'needs_eval' AND type = 'task' AND next_eval_at <= %s
                ORDER BY next_eval_at ASC, id ASC
                LIMIT %s
                """,
                (now, limit),
            )
            return [dict(r) for r in cur.fetchall()]


def list_stale_task_evals(cutoff: Any, limit: int = 100) -> List[Dict[str, Any]]:
    """needs_eval tasks whose message is older than `cutoff` (48 h fallback)."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, source_id, title, event_date::text, due_date::text, raw_text,
                       source_chat, source_label, msg_ts, created_at
                FROM pending_commitments
                WHERE status = 'needs_eval' AND type = 'task'
                  AND COALESCE(msg_ts, created_at) < %s
                ORDER BY id ASC
                LIMIT %s
                """,
                (cutoff, limit),
            )
            return [dict(r) for r in cur.fetchall()]


def release_needs_eval_tasks(today: str | None = None) -> int:
    """Task judge turned off: waiting tasks take the pattern-final status.

    Past event/due dates (before `today`, YYYY-MM-DD; default CURRENT_DATE) are cleared
    so the row is listed. 'undated' when no date is left and reply debts are on, else
    'pending'. No capture side effects (ingest/graph/notify) run on release.
    """
    from services.whatsapp_processor import reply_debts_enabled

    undated = reply_debts_enabled()
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE pending_commitments
                SET event_date = CASE WHEN event_date < COALESCE(%(t)s::date, CURRENT_DATE)
                                      THEN NULL ELSE event_date END,
                    due_date = CASE WHEN due_date < COALESCE(%(t)s::date, CURRENT_DATE)
                                    THEN NULL ELSE due_date END,
                    next_eval_at = NULL,
                    status = CASE WHEN %(u)s
                                       AND (event_date IS NULL OR event_date < COALESCE(%(t)s::date, CURRENT_DATE))
                                       AND (due_date IS NULL OR due_date < COALESCE(%(t)s::date, CURRENT_DATE))
                                  THEN 'undated' ELSE 'pending' END
                WHERE status = 'needs_eval' AND type = 'task'
                """,
                {"t": today, "u": undated},
            )
            n = cur.rowcount
        conn.commit()
    return n


def bump_promise_eval(commitment_id: int, next_eval_at: Any) -> bool:
    """Reschedule a failed evaluation: next_eval_at set, eval_attempts + 1."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE pending_commitments
                SET next_eval_at = %s, eval_attempts = eval_attempts + 1
                WHERE id = %s AND status = 'needs_eval'
                """,
                (next_eval_at, commitment_id),
            )
            ok = cur.rowcount > 0
        conn.commit()
    return ok


def list_promises_to_sweep(now: Any, limit: int = 50, *, max_age_days: int = 14,
                           min_gap_hours: int = 20) -> List[Dict[str, Any]]:
    """Pending whatsapp promises (≤ max_age_days old) not swept within min_gap_hours."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, source_id, title, due_date::text, raw_text, source_chat,
                       msg_ts, created_at, last_swept_at
                FROM pending_commitments
                WHERE status = 'pending' AND type = 'promise' AND source = 'whatsapp_from_me'
                  AND source_chat IS NOT NULL AND source_chat <> ''
                  AND created_at >= %s::timestamptz - make_interval(days => %s)
                  AND (last_swept_at IS NULL
                       OR last_swept_at < %s::timestamptz - make_interval(hours => %s))
                ORDER BY id ASC
                LIMIT %s
                """,
                (now, max_age_days, now, min_gap_hours, limit),
            )
            return [dict(r) for r in cur.fetchall()]


def mark_promise_swept(commitment_id: int, ts: Any) -> bool:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE pending_commitments SET last_swept_at = %s WHERE id = %s",
                (ts, commitment_id),
            )
            ok = cur.rowcount > 0
        conn.commit()
    return ok


def mark_promise_done_by_sweep(commitment_id: int) -> bool:
    """Fulfilment found by the daily sweep: pending → done (guarded)."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE pending_commitments
                SET status = 'done', confirmed_via = 'auto-sweep'
                WHERE id = %s AND status = 'pending'
                """,
                (commitment_id,),
            )
            ok = cur.rowcount > 0
        conn.commit()
    return ok


def list_pending_promises(limit: int = 500) -> List[Dict[str, Any]]:
    """Every pending type='promise' row (any source), oldest first (re-evaluation)."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, source_id, title, due_date::text, raw_text, source_chat,
                       msg_ts, created_at
                FROM pending_commitments
                WHERE status = 'pending' AND type = 'promise'
                ORDER BY id ASC
                LIMIT %s
                """,
                (limit,),
            )
            return [dict(r) for r in cur.fetchall()]


def update_pending_promise(commitment_id: int, title: str | None, due_date: str | None,
                           clear_due: bool = False) -> bool:
    """Retitle / redate a still-pending promise (guarded by status='pending')."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE pending_commitments
                SET title = COALESCE(%s, title),
                    due_date = CASE WHEN %s THEN NULL ELSE COALESCE(%s, due_date) END
                WHERE id = %s AND status = 'pending' AND type = 'promise'
                """,
                (title or None, clear_due, due_date or None, commitment_id),
            )
            ok = cur.rowcount > 0
        conn.commit()
    return ok


def finish_pending_promise(commitment_id: int, new_status: str, confirmed_via: str) -> bool:
    """Re-evaluation outcome for a pending promise (dismissed/done), guarded by 'pending'."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE pending_commitments
                SET status = %s, confirmed_via = %s
                WHERE id = %s AND status = 'pending' AND type = 'promise'
                """,
                (new_status, confirmed_via, commitment_id),
            )
            ok = cur.rowcount > 0
        conn.commit()
    return ok


def list_pending_commitments(limit: int = 50, *, include_past: bool = False) -> List[Dict[str, Any]]:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            past_filter = ""
            if not include_past:
                past_filter = """
                  AND NOT (
                    (event_date IS NOT NULL AND event_date < CURRENT_DATE)
                    OR (due_date IS NOT NULL AND due_date < CURRENT_DATE)
                  )
                """
            cur.execute(
                f"""
                SELECT id, source, source_id, type, title,
                       event_date::text, event_time, due_date::text,
                       priority, status, raw_text, source_chat, source_label,
                       confirmed_at, confirmed_via, created_at
                FROM pending_commitments
                WHERE status = 'pending'
                {past_filter}
                ORDER BY
                    CASE priority
                        WHEN 'urgent' THEN 0
                        WHEN 'work' THEN 1
                        WHEN 'university' THEN 2
                        ELSE 3
                    END,
                    COALESCE(event_date, due_date) ASC NULLS LAST,
                    created_at DESC
                LIMIT %s
                """,  # noqa: S608 — past_filter is one of two literal fragments, never user input; limit is bound
                (limit,),
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def update_commitment_status(
    commitment_id: int,
    status: str,
    *,
    confirmed_via: str | None = None,
) -> bool:
    with _conn() as conn:
        with conn.cursor() as cur:
            if status == "scheduled" and confirmed_via:
                cur.execute(
                    """
                    UPDATE pending_commitments
                    SET status = %s, confirmed_at = NOW(), confirmed_via = %s
                    WHERE id = %s AND status = 'pending'
                    """,
                    (status, confirmed_via, commitment_id),
                )
            else:
                cur.execute(
                    """
                    UPDATE pending_commitments
                    SET status = %s
                    WHERE id = %s AND status = 'pending'
                    """,
                    (status, commitment_id),
                )
            ok = cur.rowcount > 0
        conn.commit()
    return ok


def list_scheduled_today(limit: int = 50) -> List[Dict[str, Any]]:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, source, source_id, type, title,
                       event_date::text, event_time, due_date::text,
                       priority, status, source_chat, source_label,
                       confirmed_at, confirmed_via, created_at
                FROM pending_commitments
                WHERE status = 'scheduled'
                  AND (
                    event_date = CURRENT_DATE
                    OR due_date = CURRENT_DATE
                    OR confirmed_at::date = CURRENT_DATE
                  )
                ORDER BY confirmed_at DESC NULLS LAST, created_at DESC
                LIMIT %s
                """,
                (limit,),
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def list_whatsapp_contact_sources(limit: int = 50) -> List[Dict[str, Any]]:
    """Distinct WhatsApp chats with label and commitment count."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT source_chat,
                       MAX(source_label) AS source_label,
                       COUNT(*) AS commitment_count
                FROM pending_commitments
                WHERE source_chat IS NOT NULL AND source_chat <> ''
                GROUP BY source_chat
                ORDER BY MAX(source_label) NULLS LAST, source_chat
                LIMIT %s
                """,
                (limit,),
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def _contact_identity(
    jid: str,
    display_name: str | None,
    aliases: List[str] | None,
    whatsapp_label: str | None,
) -> tuple[str, str | None, str]:
    """(kind, phone_e164, name_norm) for a contact row; pure, no DB access.

    Imported lazily: ``db`` is imported by the services, so a top-level import would cycle.
    ``phone_e164`` comes from the JID's number (never from ``phone``, which is garbage on
    groups) and only for person JIDs.
    """
    from services.evolution_discovery import fold
    from services.phone_identity import jid_kind, normalize_phone

    kind = jid_kind(jid)
    e164: str | None = None
    if kind == "person":
        # The user part of a JID is always a full international number (optionally
        # ``:device``): force the explicit-DDI path so a short number is never given +55.
        user = str(jid).split("@", 1)[0].split(":", 1)[0]
        info = normalize_phone("+" + user)
        e164 = info.e164 if info.valid else None
    names = [display_name or "", *[a for a in (aliases or []) if isinstance(a, str)], whatsapp_label or ""]
    # Names are kept SEPARATE ("display|alias|label", each folded, deduped, no empties) so the
    # search can tell "a whole name equals the query" from tokens spread over several names.
    folded: List[str] = []
    for n in names:
        f = " ".join(fold((n or "").replace("|", " ")).split())
        if f and f not in folded:
            folded.append(f)
    name_norm = "|".join(folded)
    return kind, e164, name_norm


_RETRYABLE_PG = (
    psycopg2.errors.UniqueViolation,
    psycopg2.errors.DeadlockDetected,
    psycopg2.errors.SerializationFailure,
)


def _phone_holder(cur, jid: str, e164: str | None) -> str | None:
    """JID of ANOTHER person row already holding ``e164`` (None when free)."""
    if not e164:
        return None
    cur.execute(
        "SELECT jid FROM whatsapp_contacts "
        "WHERE phone_e164 = %s AND kind = 'person' AND jid <> %s LIMIT 1",
        (e164, jid),
    )
    row = cur.fetchone()
    return row[0] if row else None


def _is_merged_alias(cur, jid: str) -> bool:
    """True when a non-``@lid`` JID is an alias of another JID (``merge_contacts`` left it
    behind): its contact row must not be recreated. ``@lid`` rows are unaffected."""
    if jid.endswith("@lid"):
        return False
    cur.execute("SELECT 1 FROM wa_jid_alias WHERE lid = %s AND phone_jid <> lid", (jid,))
    return cur.fetchone() is not None


def upsert_whatsapp_contact(
    jid: str,
    *,
    whatsapp_label: str | None = None,
    display_name: str | None = None,
    aliases: List[str] | None = None,
    phone: str | None = None,
    notes: str | None = None,
    name_source: str | None = None,
    only_if_name_source_in: tuple | None = None,
) -> bool:
    """Insert or update a WhatsApp contact row; False when a guard skipped the write.

    ``name_source`` (user | agenda | vcard) records who set ``display_name``; a
    display_name written without one counts as the user's. ``only_if_name_source_in``
    (e.g. ``(None, 'agenda', 'vcard')``) is checked under the row lock: when the stored
    source is not in it nothing is written, so a name the user sets in chat between a
    snapshot and this write is never overwritten.
    """
    if not jid:
        return True
    import json

    with _conn() as conn:
        with conn.cursor() as cur:
            if _is_merged_alias(cur, jid):
                return False  # a JID folded into another contact never gets its row back
            # Atomic against concurrent writers (webhook vs tick loops): a bare
            # SELECT-then-INSERT lost the pushName label on a duplicate-key race, and
            # SELECT-then-UPDATE overwrote it with a stale NULL.
            cur.execute(
                "INSERT INTO whatsapp_contacts (jid, aliases) VALUES (%s, '[]'::jsonb) "
                "ON CONFLICT (jid) DO NOTHING",
                (jid,),
            )
            cur.execute(
                "SELECT whatsapp_label, display_name, aliases, phone, notes, name_source "
                "FROM whatsapp_contacts WHERE jid = %s FOR UPDATE",
                (jid,),
            )
            row = cur.fetchone()
            if row:
                wl, dn, existing_aliases, ph, nt, ns = row
                if only_if_name_source_in is not None and (ns or None) not in only_if_name_source_in:
                    conn.commit()
                    return False
                merged_ns = ns
                if display_name is not None:
                    merged_ns = name_source or "user"
                elif name_source is not None:
                    merged_ns = name_source
                merged_wl = whatsapp_label if whatsapp_label is not None else wl
                merged_dn = display_name if display_name is not None else dn
                merged_ph = phone if phone is not None else ph
                merged_nt = notes if notes is not None else nt
                alias_list = list(existing_aliases or [])
                if aliases:
                    seen = {a.casefold() for a in alias_list if isinstance(a, str)}
                    for alias in aliases:
                        alias = (alias or "").strip()
                        if alias and alias.casefold() not in seen:
                            alias_list.append(alias)
                            seen.add(alias.casefold())
                kind, e164, name_norm = _contact_identity(jid, merged_dn, alias_list, merged_wl)
                dup_of = _phone_holder(cur, jid, e164)
                for attempt in (0, 1):
                    if dup_of:
                        e164 = None
                    cur.execute("SAVEPOINT upsert_contact")
                    try:
                        cur.execute(
                            """
                            UPDATE whatsapp_contacts
                            SET whatsapp_label = %s,
                                display_name = %s,
                                aliases = %s::jsonb,
                                phone = %s,
                                notes = %s,
                                name_source = %s,
                                kind = %s,
                                phone_e164 = %s,
                                name_norm = %s,
                                dup_of = %s,
                                updated_at = NOW()
                            WHERE jid = %s
                            """,
                            (
                                merged_wl,
                                merged_dn,
                                json.dumps(alias_list),
                                merged_ph,
                                merged_nt,
                                merged_ns,
                                kind,
                                e164,
                                name_norm,
                                dup_of,
                                jid,
                            ),
                        )
                        cur.execute("RELEASE SAVEPOINT upsert_contact")
                        break
                    except _RETRYABLE_PG as exc:
                        # Concurrent writer took the number between the check and the write.
                        cur.execute("ROLLBACK TO SAVEPOINT upsert_contact")
                        dup_of = _phone_holder(cur, jid, e164)
                        if attempt or (isinstance(exc, psycopg2.errors.UniqueViolation) and not dup_of):
                            raise
            else:
                # Unreachable: the placeholder INSERT ... DO NOTHING above guarantees the
                # row exists (and FOR UPDATE locks it), and rows are never deleted here.
                raise RuntimeError(f"whatsapp_contacts row missing for {jid!r} after insert")
        conn.commit()
    return True


def bulk_touch_whatsapp_labels(items: List[tuple[str, str]]) -> int:
    """Create missing contacts and fill an empty ``whatsapp_label`` in ONE round trip.

    Same rule as ``touch_contact`` (never overwrites an existing label, nor sets one equal
    to the user-chosen ``display_name``), but for the whole address book in a single
    connection: per-contact connections made every contact lookup take ~40 s.
    """
    rows = [(jid, (label or "").strip() or None) for jid, label in items if jid]
    if not rows:
        return 0
    from psycopg2.extras import execute_values

    idents = {jid: _contact_identity(jid, None, None, label) for jid, label in rows}
    e164s = [v[1] for v in idents.values() if v[1]]
    with _conn() as conn:
        for attempt in (0, 1):
            try:
                with conn.cursor() as cur:
                    # Identity columns for rows that get INSERTed (existing rows keep
                    # theirs): one query finds the numbers already taken, duplicates inside
                    # the batch are resolved in Python. Re-read on the retry.
                    holders: Dict[str, str] = {}
                    if e164s:
                        cur.execute(
                            "SELECT phone_e164, jid FROM whatsapp_contacts "
                            "WHERE kind = 'person' AND phone_e164 = ANY(%s)",
                            (e164s,),
                        )
                        holders = {p: j for p, j in cur.fetchall()}
                    cur.execute(
                        "SELECT lid FROM wa_jid_alias WHERE lid = ANY(%s) AND phone_jid <> lid AND lid NOT LIKE '%%@lid'",
                        ([jid for jid, _ in rows],),
                    )
                    merged_away = {r[0] for r in cur.fetchall()}  # folded into another contact: no row
                    batch: list[tuple] = []
                    for jid, label in rows:
                        if jid in merged_away:
                            continue
                        kind, e164, name_norm = idents[jid]
                        dup_of = None
                        if e164:
                            owner = holders.get(e164)
                            if owner and owner != jid:
                                dup_of, e164 = owner, None
                            else:
                                holders[e164] = jid
                        batch.append((jid, label, kind, e164, name_norm, dup_of))
                    if not batch:
                        conn.commit()
                        return 0
                    execute_values(
                        cur,
                        """
                        INSERT INTO whatsapp_contacts AS c (
                            jid, whatsapp_label, aliases, kind, phone_e164, name_norm, dup_of
                        )
                        VALUES %s
                        ON CONFLICT (jid) DO UPDATE SET
                            whatsapp_label = EXCLUDED.whatsapp_label,
                            name_norm = CASE
                                WHEN COALESCE(c.name_norm, '') = '' THEN EXCLUDED.name_norm
                                WHEN position('|' || EXCLUDED.name_norm || '|' in '|' || c.name_norm || '|') > 0
                                THEN c.name_norm
                                ELSE c.name_norm || '|' || EXCLUDED.name_norm END,
                            updated_at = NOW()
                        WHERE EXCLUDED.whatsapp_label IS NOT NULL
                          AND COALESCE(c.whatsapp_label, '') = ''
                          AND LOWER(COALESCE(c.display_name, '')) <> LOWER(EXCLUDED.whatsapp_label)
                        """,
                        batch,
                        template="(%s, %s, '[]'::jsonb, %s, %s, %s, %s)",
                    )
                    n = cur.rowcount
                conn.commit()
                return n
            except _RETRYABLE_PG:
                conn.rollback()
                if attempt:
                    raise
    return 0


_IDENTITY_COLS = (
    "jid", "whatsapp_label", "display_name", "aliases", "phone", "notes", "name_source",
    "created_at", "kind", "phone_e164", "name_norm", "dup_of",
)
_IDENTITY_FIELDS = ("kind", "phone_e164", "name_norm", "dup_of", "phone", "display_name", "name_source", "notes")


def _mask_jid(jid: str) -> str:
    """Last four digits of the JID's number only (never a name)."""
    digits = "".join(c for c in str(jid).split("@", 1)[0] if c.isdigit())
    return "***" + digits[-4:] if digits else "***"


def plan_contact_identity(rows: List[Dict[str, Any]]) -> tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """Pure: target identity state per row that needs a change, plus the report.

    Canonical owner of a number shared by several person rows: ``name_source='user'``,
    else a filled ``display_name``, else the oldest ``created_at`` (then jid). Losers get
    ``phone_e164`` NULL and ``dup_of`` = canonical JID. Group rows lose the garbage
    ``phone`` and the person's ``display_name`` (kept in ``notes``); ``whatsapp_label``
    is untouched. Deterministic, so a second run plans nothing.
    """
    targets: Dict[str, Dict[str, Any]] = {}
    by_phone: Dict[str, List[Dict[str, Any]]] = {}
    report: Dict[str, Any] = {
        "total": len(rows), "kinds": {}, "phone_e164_set": 0, "invalid_phone": 0,
        "groups_phone_cleared": 0, "groups_name_cleared": 0, "dup_pairs": [],
        "name_norm_set": 0, "changed": 0,
    }
    for r in rows:
        kind, e164, name_norm = _contact_identity(
            r["jid"], r.get("display_name"), r.get("aliases"), r.get("whatsapp_label")
        )
        t = {
            "kind": kind, "phone_e164": e164, "dup_of": None, "phone": r.get("phone"),
            "display_name": r.get("display_name"), "name_source": r.get("name_source"),
            "notes": r.get("notes"),
        }
        if kind == "group":
            if r.get("phone"):
                t["phone"] = None
                report["groups_phone_cleared"] += 1
            dn = r.get("display_name")
            if dn:
                t["display_name"] = None
                t["name_source"] = None
                prev = (r.get("notes") or "").strip()
                tag = f"[nome anterior removido do grupo: {dn}]"
                t["notes"] = f"{prev}\n{tag}" if prev else tag
                report["groups_name_cleared"] += 1
            # Aliases/display_name of a group may carry a person's name: label only.
            _, _, name_norm = _contact_identity(r["jid"], None, None, r.get("whatsapp_label"))
            t["name_source"] = None if not t["display_name"] else t["name_source"]
        elif kind == "person":
            if e164:
                by_phone.setdefault(e164, []).append(r)
            else:
                report["invalid_phone"] += 1
        t["name_norm"] = name_norm
        targets[r["jid"]] = t
        report["kinds"][kind] = report["kinds"].get(kind, 0) + 1
    for e164, group in by_phone.items():
        group.sort(key=lambda x: (
            x.get("name_source") != "user", not (x.get("display_name") or "").strip(),
            x.get("created_at") is None, x.get("created_at") or 0, x["jid"],
        ))
        canon = group[0]["jid"]
        for loser in group[1:]:
            targets[loser["jid"]]["phone_e164"] = None
            targets[loser["jid"]]["dup_of"] = canon
            report["dup_pairs"].append((_mask_jid(loser["jid"]), _mask_jid(canon)))
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        t = targets[r["jid"]]
        if t["phone_e164"]:
            report["phone_e164_set"] += 1
        if t["name_norm"]:
            report["name_norm_set"] += 1
        if any((t[f] or None) != (r.get(f) or None) for f in _IDENTITY_FIELDS):
            out[r["jid"]] = t
    report["changed"] = len(out)
    return out, report


def migrate_contact_identity(apply: bool = False) -> Dict[str, Any]:
    """Fill kind/phone_e164/name_norm/dup_of on ``whatsapp_contacts`` (dry-run by default).

    ``apply=True`` snapshots the table once into ``whatsapp_contacts_pre_identity`` and
    writes everything in ONE transaction (all-or-nothing). Numbers are freed before they
    are re-assigned so the partial unique index is never violated. Idempotent.
    """
    with _conn() as conn:
        try:
            with conn.cursor(cursor_factory=RealDictCursor) as cur:
                if apply:
                    # Same transaction, BEFORE the read that feeds the plan: live writers
                    # wait instead of racing the snapshot (SELECTs are not blocked).
                    cur.execute("LOCK TABLE whatsapp_contacts IN SHARE ROW EXCLUSIVE MODE")
                cur.execute(f"SELECT {', '.join(_IDENTITY_COLS)} FROM whatsapp_contacts ORDER BY jid")  # noqa: S608 — _IDENTITY_COLS is a module-level constant; no user input
                rows = [dict(r) for r in cur.fetchall()]
            targets, report = plan_contact_identity(rows)
            report["applied"] = False
            if not apply or not targets:
                conn.rollback()
                return report
            cur_by_jid = {r["jid"]: r for r in rows}
            with conn.cursor() as cur:
                backup = "whatsapp_contacts_pre_identity_" + datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
                cur.execute(f"CREATE TABLE {backup} AS TABLE whatsapp_contacts")
                report["backup_table"] = backup
                free = [j for j, t in targets.items()
                        if cur_by_jid[j].get("phone_e164") and cur_by_jid[j]["phone_e164"] != t["phone_e164"]]
                if free:
                    cur.execute(
                        "UPDATE whatsapp_contacts SET phone_e164 = NULL WHERE jid = ANY(%s)", (free,)
                    )
                for jid, t in targets.items():
                    cur.execute(
                        "UPDATE whatsapp_contacts SET kind = %s, phone_e164 = %s, name_norm = %s, "
                        "dup_of = %s, phone = %s, display_name = %s, name_source = %s, notes = %s "
                        "WHERE jid = %s",
                        (t["kind"], t["phone_e164"], t["name_norm"], t["dup_of"], t["phone"],
                         t["display_name"], t["name_source"], t["notes"], jid),
                    )
            conn.commit()
            report["applied"] = True
            return report
        except Exception:
            conn.rollback()
            raise


def format_contact_identity_report(report: Dict[str, Any]) -> str:
    kinds = ", ".join(f"{k}={v}" for k, v in sorted(report["kinds"].items())) or "-"
    lines = [
        f"contact identity ({'APPLIED' if report.get('applied') else 'dry-run'})",
        f"  rows: {report['total']}  by kind: {kinds}",
        f"  phone_e164 set: {report['phone_e164_set']}  invalid person numbers: {report['invalid_phone']}",
        f"  groups cleaned: phone={report['groups_phone_cleared']} display_name={report['groups_name_cleared']}",
        f"  name_norm filled: {report['name_norm_set']}",
        f"  rows to change: {report['changed']}",
        f"  duplicates (dup_of): {len(report['dup_pairs'])}",
    ]
    lines += [f"    {a} -> canonical {b}" for a, b in report["dup_pairs"]]
    if report.get("backup_table"):
        lines += [
            f"  backup table: {report['backup_table']} (holds contact names: sensitive data)",
            f"  drop it when no longer needed: DROP TABLE {report['backup_table']};",
        ]
    return "\n".join(lines)


def get_whatsapp_contact(jid: str) -> Dict[str, Any] | None:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT jid, whatsapp_label, display_name, aliases, phone, notes,
                       name_source, kind, phone_e164, name_norm, dup_of,
                       created_at, updated_at
                FROM whatsapp_contacts
                WHERE jid = %s
                """,
                (jid,),
            )
            row = cur.fetchone()
    return dict(row) if row else None


def _like_escape(token: str) -> str:
    return token.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_whatsapp_contacts(
    name_tokens: List[str],
    phone_variants: List[str],
    kinds: List[str] | None = None,
    limit: int = 10,
    *,
    phone_partial: str = "",
) -> List[Dict[str, Any]]:
    """The single contact search (SQL): by folded name, alias or phone.

    A row matches when EVERY token of ``name_tokens`` (already folded by the caller via
    ``evolution_discovery.fold``) is inside ``name_norm``, OR its number equals one of
    ``phone_variants`` (digits, or ``<digits>@s.whatsapp.net`` JIDs; ``phone_e164`` or the
    JID's number), OR ``phone_partial`` (>= 4 digits) is the END of a person JID's number.
    Order: a whole name equal to the query first, then person < lid < other < group (by JID
    suffix), shorter ``name_norm``, jid. ``name_norm`` holds names separated by ``|``.
    A row with ``dup_of`` set is left out while its canonical row exists, unless the number
    matched exactly. ``kinds`` restricts to those kinds (derived from the JID suffix)."""
    toks = [t for t in (name_tokens or []) if t]
    digits = sorted({d for d in ("".join(ch for ch in str(v).split("@", 1)[0] if ch.isdigit())
                                  for v in (phone_variants or [])) if d})
    partial = "".join(ch for ch in (phone_partial or "") if ch.isdigit())
    if len(partial) < 4:
        partial = ""
    if not toks and not digits and not partial:
        return []
    num = "split_part(split_part(w.jid, '@', 1), ':', 1)"
    # Kind from the JID suffix, not the column: rows not yet migrated (kind NULL) must rank
    # and filter the same as migrated ones.
    jkind = (
        "(CASE WHEN w.jid LIKE '%%@s.whatsapp.net' THEN 'person' WHEN w.jid LIKE '%%@lid' THEN 'lid' "
        "WHEN w.jid LIKE '%%@g.us' THEN 'group' ELSE 'other' END)"
    )
    exact_phone = f"(w.phone_e164 = ANY(%(digits)s) OR {num} = ANY(%(digits)s))"
    conds: List[str] = []
    params: Dict[str, Any] = {"digits": digits, "limit": max(1, int(limit))}
    if toks:
        parts = []
        for i, t in enumerate(toks):
            params[f"t{i}"] = f"%{_like_escape(t)}%"
            parts.append(f"COALESCE(w.name_norm, '') LIKE %(t{i})s")
        conds.append("(" + " AND ".join(parts) + ")")
    if digits:
        conds.append(exact_phone)
    if partial:
        # Suffix of a person's number only ("final 4821"): never @lid/other/group.
        params["partial"] = f"%{_like_escape(partial)}"
        conds.append(f"({jkind} = 'person' AND {num} LIKE %(partial)s)")
    where = "(" + " OR ".join(conds) + ")"
    canon = "NOT EXISTS (SELECT 1 FROM whatsapp_contacts c2 WHERE c2.jid = w.dup_of)"
    if digits:
        where += f" AND (w.dup_of IS NULL OR {exact_phone} OR {canon})"
    else:
        where += f" AND (w.dup_of IS NULL OR {canon})"
    if kinds:
        params["kinds"] = list(kinds)
        where += f" AND {jkind} = ANY(%(kinds)s)"
    params["exact"] = "%|" + _like_escape(" ".join(toks)) + "|%"
    has_exact = "1" if toks else "0"
    sql = f"""
        SELECT w.jid, w.whatsapp_label, w.display_name, w.aliases, w.phone, w.notes,
               w.name_source, w.kind, w.phone_e164, w.name_norm, w.dup_of
        FROM whatsapp_contacts w
        WHERE {where}
        ORDER BY (CASE WHEN {has_exact} = 1 AND ('|' || COALESCE(w.name_norm, '') || '|') LIKE %(exact)s
                       THEN 0 ELSE 1 END),
                 (CASE WHEN w.jid LIKE '%%@s.whatsapp.net' THEN 0 WHEN w.jid LIKE '%%@lid' THEN 1
                       WHEN w.jid LIKE '%%@g.us' THEN 3 ELSE 2 END),
                 length(COALESCE(w.name_norm, '')), w.jid
        LIMIT %(limit)s
    """  # noqa: S608 — only fixed SQL fragments are interpolated; every value is a bound parameter
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def set_name_prompt_ignored(jid: str, until: Any) -> None:
    """Stop the weekly "conversas sem nome" question for ``jid`` until ``until``."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO whatsapp_contacts (jid, aliases, name_prompt_ignored_until) "
                "VALUES (%s, '[]'::jsonb, %s) "
                "ON CONFLICT (jid) DO UPDATE SET name_prompt_ignored_until = EXCLUDED.name_prompt_ignored_until",
                (jid, until),
            )
        conn.commit()


def list_whatsapp_contacts_db(limit: int = 500) -> List[Dict[str, Any]]:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT jid, whatsapp_label, display_name, aliases, phone, notes,
                       name_source, name_prompt_ignored_until,
                       kind, phone_e164, name_norm, dup_of, created_at, updated_at
                FROM whatsapp_contacts
                ORDER BY COALESCE(display_name, whatsapp_label, jid)
                LIMIT %s
                """,
                (limit,),
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def list_commitments_for_chat(jid: str, limit: int = 15) -> List[Dict[str, Any]]:
    """Recent commitments for a WhatsApp chat (any status)."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, type, title, status,
                       event_date::text, due_date::text,
                       source_label, created_at
                FROM pending_commitments
                WHERE source_chat = %s
                  AND status <> 'needs_eval'
                  AND confirmed_via IS DISTINCT FROM 'auto-eval'
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (jid, limit),
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def list_commitments_for_chat_since(
    jid: str,
    *,
    days: int = 30,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """Commitments for a chat created within the last N days."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT id, type, title, status,
                       event_date::text, due_date::text,
                       source_label, raw_text, created_at
                FROM pending_commitments
                WHERE source_chat = %s
                  AND status <> 'needs_eval'
                  AND confirmed_via IS DISTINCT FROM 'auto-eval'
                  AND created_at >= NOW() - (%s || ' days')::interval
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (jid, str(int(days)), limit),
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def count_unnotified_pending() -> int:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*) FROM pending_commitments
                WHERE status = 'pending' AND notified_at IS NULL
                """
            )
            return int(cur.fetchone()[0])


def save_tool_snapshot(session_id: str, tool_name: str, payload: Dict[str, Any]) -> None:
    import json

    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO session_tool_snapshots (session_id, tool_name, payload)
                VALUES (%s, %s, %s::jsonb)
                """,
                (session_id, tool_name, json.dumps(payload)),
            )
        conn.commit()


def load_tool_snapshots(session_id: str, limit: int = 5) -> List[Dict[str, Any]]:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT tool_name, payload, created_at
                FROM session_tool_snapshots
                WHERE session_id = %s
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (session_id, limit),
            )
            rows = cur.fetchall()
    out: List[Dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        if item.get("created_at"):
            item["created_at"] = str(item["created_at"])
        out.append(item)
    return out


def mark_pending_notified(ids: List[int]) -> None:
    if not ids:
        return
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE pending_commitments
                SET notified_at = NOW()
                WHERE id = ANY(%s)
                """,
                (ids,),
            )
        conn.commit()


# --- turn_log / probe_log (evi-usage-validation) ------------------------------
# Retention: services/log_retention.py only prunes files (jsonl), it is not
# table-driven. turn_log (180 days) pruning must be added by a later task.

TURN_REPLY_MAX_CHARS = 2000


def insert_turn(
    *,
    session_id: str,
    channel: str,
    user_text: str,
    reply_text: str | None = None,
    tools: List[Dict[str, Any]] | None = None,
    latency_ms: int | None = None,
    llm_calls: int | None = None,
    error: str | None = None,
    is_test: bool = False,
    tokens_in: int | None = None,
    tokens_out: int | None = None,
    input_kind: str = "text",
    validation: List[Dict[str, Any]] | None = None,
) -> int:
    """Record one agent turn. `tools` is [{name, ok, reason, ms}]; `validation` is
    [{kind}] (answer-validation flag kinds only) or None. Returns the id."""
    import json

    if reply_text is not None:
        reply_text = reply_text[:TURN_REPLY_MAX_CHARS]
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO turn_log
                    (session_id, channel, user_text, reply_text, tools,
                     latency_ms, llm_calls, error, is_test, tokens_in, tokens_out,
                     input_kind, validation)
                VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                RETURNING id
                """,
                (
                    session_id,
                    channel,
                    user_text,
                    reply_text,
                    json.dumps(tools or []),
                    latency_ms,
                    llm_calls,
                    error,
                    is_test,
                    tokens_in,
                    tokens_out,
                    input_kind or "text",
                    json.dumps(validation) if validation is not None else None,
                ),
            )
            turn_id = int(cur.fetchone()[0])
        conn.commit()
    return turn_id


def set_turn_judge(turn_id: int, judge: Dict[str, Any]) -> None:
    """Store the answer-judge verdict on a turn: integers 1-5 per dimension plus the short model
    name, nothing else (no text)."""
    import json

    clean: Dict[str, Any] = {}
    for k in ("groundedness", "correctness", "completeness", "clarity"):
        v = judge.get(k)
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 5:
            return  # incomplete/invalid verdict: store nothing
        clean[k] = v
    clean["model"] = str(judge.get("model") or "")[:40]
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE turn_log SET judge = %s::jsonb WHERE id = %s", (json.dumps(clean), int(turn_id)))
        conn.commit()


def capabilities_used_since(since) -> set[str]:
    """Markers of what the user's real (non-test, non-scheduled) turns used since ``since``: the names of
    the tools that ran (not failed) and ``input_kind:<kind>`` (voice, button, ...)."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT DISTINCT t->>'name'
                FROM turn_log,
                     jsonb_array_elements(
                         CASE WHEN jsonb_typeof(tools) = 'array' THEN tools ELSE '[]'::jsonb END
                     ) AS t
                WHERE ts >= %s AND NOT is_test AND channel <> 'scheduled'
                  AND jsonb_typeof(t) = 'object'
                  AND COALESCE(t->>'ok', 'true') <> 'false'
                UNION
                SELECT DISTINCT 'input_kind:' || input_kind
                FROM turn_log
                WHERE ts >= %s AND NOT is_test AND channel <> 'scheduled'
                """,
                (since, since),
            )
            rows = cur.fetchall()
    return {r[0] for r in rows if r[0]}


def set_turn_feedback(session_id: str, feedback: str, note: str | None = None) -> int | None:
    """Attach feedback ('bom'|'ruim') to the latest non-command turn of the session.

    Returns the turn id, or None when the session has no such turn.
    """
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE turn_log
                SET feedback = %s, feedback_note = %s
                WHERE id = (
                    SELECT id FROM turn_log
                    WHERE session_id = %s AND user_text NOT LIKE '/%%'
                    ORDER BY ts DESC, id DESC
                    LIMIT 1
                )
                RETURNING id
                """,
                (feedback, note, session_id),
            )
            row = cur.fetchone()
        conn.commit()
    return int(row[0]) if row else None


def set_turn_tg_message_id(session_id: str, user_text: str, message_id: int) -> int | None:
    """Remember the Telegram message that carried the reply of the latest turn of this
    session with this user text (not yet linked). Returns the turn id, or None."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE turn_log SET tg_message_id = %s
                WHERE id = (
                    SELECT id FROM turn_log
                    WHERE session_id = %s AND user_text = %s AND tg_message_id IS NULL
                      AND ts > now() - interval '5 minutes'
                    ORDER BY ts DESC, id DESC
                    LIMIT 1
                )
                RETURNING id
                """,
                (int(message_id), session_id, user_text),
            )
            row = cur.fetchone()
        conn.commit()
    return int(row[0]) if row else None


def set_turn_feedback_by_message(session_id: str, message_id: int, feedback: str) -> int | None:
    """Set feedback ('bom'|'ruim') on the turn whose reply was Telegram message `message_id`
    (a reaction); the free-text note is left alone. Returns the turn id, or None."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE turn_log SET feedback = %s
                WHERE id = (
                    SELECT id FROM turn_log
                    WHERE session_id = %s AND tg_message_id = %s
                    ORDER BY ts DESC, id DESC
                    LIMIT 1
                )
                RETURNING id
                """,
                (feedback, session_id, int(message_id)),
            )
            row = cur.fetchone()
        conn.commit()
    return int(row[0]) if row else None


def list_turns(since, until, include_test: bool = False) -> List[Dict[str, Any]]:
    """Turns with since <= ts < until, oldest first. Test turns excluded by default."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT * FROM turn_log
                WHERE ts >= %s AND ts < %s
                  AND (%s OR NOT is_test)
                ORDER BY ts ASC, id ASC
                """,
                (since, until, include_test),
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def get_turn(turn_id: int) -> Dict[str, Any] | None:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM turn_log WHERE id = %s", (turn_id,))
            row = cur.fetchone()
    return dict(row) if row else None


def get_session_turns_around(turn_id: int) -> Dict[str, Dict[str, Any] | None]:
    """Previous and next turn of the same session: {"prev": row|None, "next": row|None}."""
    turn = get_turn(turn_id)
    out: Dict[str, Dict[str, Any] | None] = {"prev": None, "next": None}
    if not turn:
        return out
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT * FROM turn_log
                WHERE session_id = %s AND (ts, id) < (%s, %s)
                ORDER BY ts DESC, id DESC LIMIT 1
                """,
                (turn["session_id"], turn["ts"], turn["id"]),
            )
            row = cur.fetchone()
            out["prev"] = dict(row) if row else None
            cur.execute(
                """
                SELECT * FROM turn_log
                WHERE session_id = %s AND (ts, id) > (%s, %s)
                ORDER BY ts ASC, id ASC LIMIT 1
                """,
                (turn["session_id"], turn["ts"], turn["id"]),
            )
            row = cur.fetchone()
            out["next"] = dict(row) if row else None
    return out


def update_turn_signals(turn_id: int, signals: Dict[str, Any]) -> None:
    import json

    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE turn_log SET signals = %s::jsonb WHERE id = %s",
                (json.dumps(signals), turn_id),
            )
        conn.commit()


def delete_turns_older_than(days: int) -> int:
    """Retention: delete turn_log rows older than `days`. Returns rows deleted."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM turn_log WHERE ts < now() - make_interval(days => %s)",
                (int(days),),
            )
            deleted = cur.rowcount
        conn.commit()
    return int(deleted)


def insert_probe(day, check_name: str, ok: bool, reason: str | None = None, ms: int | None = None) -> int:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO probe_log (day, check_name, ok, reason, ms)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
                """,
                (day, check_name, ok, reason, ms),
            )
            probe_id = int(cur.fetchone()[0])
        conn.commit()
    return probe_id


def probe_already_notified(day, check_name: str) -> bool:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT EXISTS (SELECT 1 FROM probe_log "
                "WHERE day = %s AND check_name = %s AND notified)",
                (day, check_name),
            )
            return bool(cur.fetchone()[0])


def claim_probe_notification(day, check_name: str) -> bool:
    """Atomically claim the (day, check) warning slot. True only for the first caller."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO probe_notified (day, check_name) VALUES (%s, %s)
                ON CONFLICT DO NOTHING RETURNING 1
                """,
                (day, check_name),
            )
            claimed = cur.fetchone() is not None
        conn.commit()
    return claimed


def release_probe_notification(day, check_name: str) -> None:
    """Give the claim back (send failed) so the next run can retry."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM probe_notified WHERE day = %s AND check_name = %s",
                (day, check_name),
            )
        conn.commit()


def mark_probe_notified(day, check_name: str) -> None:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE probe_log SET notified = true WHERE day = %s AND check_name = %s",
                (day, check_name),
            )
        conn.commit()


def record_source(source: str, ok: bool, reason: str | None = None, now=None) -> None:
    """Upsert the current state of a source. down_since is set on the first failure
    (or an ok -> fail transition), kept while it stays down, cleared on ok."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO source_status (source, ok, reason, down_since, checked_at)
                VALUES (%(s)s, %(ok)s, %(r)s,
                        CASE WHEN %(ok)s THEN NULL ELSE COALESCE(%(now)s, now()) END,
                        COALESCE(%(now)s, now()))
                ON CONFLICT (source) DO UPDATE SET
                    ok = EXCLUDED.ok,
                    reason = EXCLUDED.reason,
                    down_since = CASE
                        WHEN EXCLUDED.ok THEN NULL
                        WHEN source_status.ok OR source_status.down_since IS NULL
                            THEN EXCLUDED.down_since
                        ELSE source_status.down_since END,
                    checked_at = EXCLUDED.checked_at
                """,
                {"s": source, "ok": ok, "r": reason, "now": now},
            )
        conn.commit()


def clear_source_down(source: str) -> bool:
    """Mark a source ok only if it is recorded as down; never creates a row.
    Returns True when a stale outage was cleared."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE source_status SET ok = true, reason = NULL, down_since = NULL, "
                "checked_at = now() WHERE source = %s AND NOT ok",
                (source,),
            )
            cleared = cur.rowcount > 0
        conn.commit()
    return cleared


def list_sources_down() -> List[Dict[str, Any]]:
    """Sources whose last check failed, oldest outage first."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT source, ok, reason, down_since, checked_at FROM source_status "
                "WHERE NOT ok ORDER BY down_since, source"
            )
            return [dict(r) for r in cur.fetchall()]


def list_probes(since, until) -> List[Dict[str, Any]]:
    """Probe rows with since <= day <= until, oldest first."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                SELECT * FROM probe_log
                WHERE day >= %s AND day <= %s
                ORDER BY ts ASC, id ASC
                """,
                (since, until),
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


# --- briefing_log (evi-morning-briefing) --------------------------------------
# One row per (day, kind). `day` is the local (EVI_TIMEZONE) date supplied by the
# caller (from now_local()). A failed send (ok=false) is overwritten by a retry.


def claim_briefing(day, kind: str, stale_minutes: int = 10) -> int | None:
    """Atomically claim the (day, kind) send slot before assembling the briefing.

    Inserts an in-progress row (ok=false, sections '{}'). If a row already exists it is
    re-claimed only when it is a failed/abandoned attempt (not ok) older than
    ``stale_minutes``. Returns the row id, or None when someone else holds the claim or
    the briefing was already sent (callers tell the two apart via briefing_sent_today).
    """
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO briefing_log (day, kind, ok, sections)
                VALUES (%s, %s, false, '{}'::jsonb)
                ON CONFLICT (day, kind) DO UPDATE
                SET sent_at = now()
                WHERE NOT briefing_log.ok
                  AND briefing_log.sent_at < now() - make_interval(mins => %s)
                RETURNING id
                """,
                (day, kind, int(stale_minutes)),
            )
            row = cur.fetchone()
        conn.commit()
    return int(row[0]) if row else None


def record_briefing(day, kind: str, ok: bool, sections: Dict[str, Any]) -> int:
    """UPSERT the (day, kind) briefing row; a retry or force resend overwrites
    sections. Never downgrades ok=true to false; sent_at/replied_at are refreshed only
    when the new send is ok (a successful resend). A failed attempt on a not-ok row
    backdates sent_at so the claim is released and an immediate retry is allowed.
    Returns the row id."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO briefing_log (day, kind, ok, sections)
                VALUES (%s, %s, %s, %s::jsonb)
                ON CONFLICT (day, kind) DO UPDATE
                SET ok = briefing_log.ok OR EXCLUDED.ok,
                    sections = EXCLUDED.sections,
                    sent_at = CASE WHEN EXCLUDED.ok THEN now()
                                   WHEN briefing_log.ok THEN briefing_log.sent_at
                                   ELSE now() - interval '1 day' END,
                    replied_at = CASE WHEN EXCLUDED.ok THEN NULL
                                      ELSE briefing_log.replied_at END
                RETURNING id
                """,
                (day, kind, ok, json.dumps(sections or {})),
            )
            row_id = int(cur.fetchone()[0])
        conn.commit()
    return row_id


def briefing_sent_today(day, kind: str) -> bool:
    """True only if a successful (ok=true) briefing exists for (day, kind)."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT EXISTS (SELECT 1 FROM briefing_log "
                "WHERE day = %s AND kind = %s AND ok)",
                (day, kind),
            )
            return bool(cur.fetchone()[0])


def get_briefing(day, kind: str) -> Dict[str, Any] | None:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM briefing_log WHERE day = %s AND kind = %s",
                (day, kind),
            )
            row = cur.fetchone()
    return dict(row) if row else None


def mark_briefing_replied_window(hours: int = 3) -> list[str]:
    """Mark every ok briefing sent within the last ``hours`` and not yet replied.

    Returns the kinds marked (empty when none). Window-based, so it also works across
    midnight (an evening briefing answered after 00:00).
    """
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE briefing_log SET replied_at = now()
                WHERE ok AND replied_at IS NULL
                  AND sent_at >= now() - make_interval(hours => %s)
                RETURNING kind
                """,
                (int(hours),),
            )
            kinds = [r[0] for r in cur.fetchall()]
        conn.commit()
    return kinds


def mark_briefing_replied(day, kind: str) -> bool:
    """Set replied_at once (only if NULL, on an ok=true row). True on first mark."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE briefing_log SET replied_at = now()
                WHERE day = %s AND kind = %s AND ok AND replied_at IS NULL
                RETURNING 1
                """,
                (day, kind),
            )
            marked = cur.fetchone() is not None
        conn.commit()
    return marked


def set_briefing_feedback(day, kind: str, value: str) -> bool:
    """Store the user's 👍/👎 (``up`` | ``down``) for the (day, kind) briefing; the last
    tap wins. False when there is no such row or the value is not allowed."""
    if value not in ("up", "down"):
        return False
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE briefing_log SET feedback = %s WHERE day = %s AND kind = %s RETURNING 1",
                (value, day, kind),
            )
            found = cur.fetchone() is not None
        conn.commit()
    return found


# --- reminders (evi-reminders) ------------------------------------------------
# status: pending | firing | sent | done | cancelled | failed. All datetimes are aware.
# due_at holds the series schedule (anchor for recurrence); snooze_until, when set,
# overrides it for ONE delivery: effective fire time = COALESCE(snooze_until, due_at).
# claim_due() is the only way a tick takes ownership of a due row (SKIP LOCKED),
# so two concurrent ticks never fire the same reminder.

_EFFECTIVE = "COALESCE(snooze_until, due_at)"


def create_reminder(text: str, due_at, repeat: str | None, chat_id: str,
                    created_from: str, anchor_day: int | None = None) -> int:
    """anchor_day (monthly only): local day of month of the original due_at, so a
    31st reminder clamped to Feb 28 returns to the 31st in March."""
    if repeat == "monthly" and anchor_day is None:
        from tools.calendar_time import evi_timezone
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            tz = ZoneInfo(evi_timezone())
        except (ZoneInfoNotFoundError, ValueError):
            tz = ZoneInfo("America/Sao_Paulo")
        anchor_day = due_at.astimezone(tz).day
    if repeat != "monthly":
        anchor_day = None
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO reminders (text, due_at, repeat, chat_id, created_from, anchor_day) "
                "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                (text, due_at, repeat, chat_id, created_from, anchor_day),
            )
            rid = cur.fetchone()[0]
        conn.commit()
    return rid


def get_reminder(reminder_id: int) -> Dict[str, Any] | None:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM reminders WHERE id = %s", (reminder_id,))
            row = cur.fetchone()
    return dict(row) if row else None


def list_reminders(chat_id: str | None = None, statuses=("pending",),
                   limit: int = 50) -> List[Dict[str, Any]]:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM reminders WHERE status = ANY(%s) "  # noqa: S608 — interpolated _EFFECTIVE is a module-level constant; values are bound via %s
                "AND (%s::text IS NULL OR chat_id = %s) "
                f"ORDER BY {_EFFECTIVE}, id LIMIT %s",
                (list(statuses), chat_id, chat_id, limit),
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def claim_due(now, limit: int = 20) -> List[Dict[str, Any]]:
    """Atomically move due 'pending' rows (effective time <= now) to 'firing'."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "UPDATE reminders SET status = 'firing', claimed_at = now() "  # noqa: S608 — interpolated _EFFECTIVE is a module-level constant; values are bound via %s
                "WHERE id IN (SELECT id FROM reminders "
                f"             WHERE status = 'pending' AND {_EFFECTIVE} <= %s "
                f"             ORDER BY {_EFFECTIVE} FOR UPDATE SKIP LOCKED LIMIT %s) "
                "RETURNING *",
                (now, limit),
            )
            rows = cur.fetchall()
        conn.commit()
    return sorted(
        (dict(r) for r in rows),
        key=lambda r: (r["snooze_until"] or r["due_at"], r["id"]),
    )


_FIRE_LOG_SQL = (
    "INSERT INTO reminder_fires (reminder_id, due_at, fired_at, drift_s) "  # noqa: S608 — interpolated _EFFECTIVE is a module-level constant; values are bound via %s
    f"SELECT id, {_EFFECTIVE}, %s, %s FROM reminders WHERE id = %s"
)


def log_reminder_fire(reminder_id: int, fired_at, drift_s: int) -> None:
    """Per-occurrence fire log (a recurring row is overwritten on every fire).

    The scheduled time is read from the row, so call before it advances. finish_fired()
    does this in its own transaction; this is for callers that need it standalone.
    """
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(_FIRE_LOG_SQL, (fired_at, drift_s, reminder_id))
        conn.commit()


def finish_fired(reminder_id: int, fired_at, drift_s: int, next_due_at=None) -> bool:
    """Record a delivered occurrence: one-off -> 'sent'; recurring -> 'pending' at next_due_at.

    Only acts on a 'firing' row (False otherwise, nothing logged). Also appends the
    occurrence to reminder_fires (same transaction, before due_at moves) and clears
    snooze_until.
    """
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM reminders WHERE id = %s AND status = 'firing' FOR UPDATE",
                (reminder_id,),
            )
            if cur.fetchone() is None:
                conn.rollback()
                return False
            cur.execute(_FIRE_LOG_SQL, (fired_at, drift_s, reminder_id))
            if next_due_at is None:
                cur.execute(
                    "UPDATE reminders SET status = 'sent', snooze_until = NULL, "
                    "fired_at = %s, drift_s = %s WHERE id = %s AND status = 'firing'",
                    (fired_at, drift_s, reminder_id),
                )
            else:
                cur.execute(
                    "UPDATE reminders SET status = 'pending', due_at = %s, snooze_until = NULL, "
                    "fired_at = %s, drift_s = %s WHERE id = %s AND status = 'firing'",
                    (next_due_at, fired_at, drift_s, reminder_id),
                )
        conn.commit()
    return True


def release_reminder(reminder_id: int) -> None:
    """Failed send: give a 'firing' row back to the next tick."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE reminders SET status = 'pending' "
                "WHERE id = %s AND status = 'firing'",
                (reminder_id,),
            )
        conn.commit()


def fail_reminder(reminder_id: int) -> None:
    """Undeliverable for good (e.g. Telegram not configured): 'firing' -> 'failed'."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE reminders SET status = 'failed' "
                "WHERE id = %s AND status = 'firing'",
                (reminder_id,),
            )
        conn.commit()


def requeue_stuck(older_than_minutes: int = 5) -> int:
    """'firing' rows whose claim is older than the threshold (crashed tick) -> 'pending'."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE reminders SET status = 'pending' WHERE status = 'firing' "
                "AND claimed_at < now() - make_interval(mins => %s)",
                (older_than_minutes,),
            )
            n = cur.rowcount
        conn.commit()
    return n


# --- scheduled tasks (evi-scheduled-tasks) -------------------------------------
# A task runs when active AND next_at <= now. claim_scheduled_task() is a
# compare-and-swap on next_at (advance it + bump the per-day counter in ONE
# statement), so two ticks can never run the same occurrence.


_SCHED_LOCK_KEY = 7_301_001  # pg_advisory_xact_lock: serializes the active-cap check + write


def create_scheduled_task(title: str, prompt: str, next_at, repeat: str | None,
                          max_active: int | None = None) -> int | None:
    """Insert a task. With ``max_active`` the count + insert are one serialized
    transaction (advisory lock), so concurrent creates cannot exceed the cap; returns
    None when the cap is reached."""
    with _conn() as conn:
        with conn.cursor() as cur:
            if max_active is not None:
                cur.execute("SELECT pg_advisory_xact_lock(%s)", (_SCHED_LOCK_KEY,))
                cur.execute(
                    "SELECT COUNT(*) FROM scheduled_tasks WHERE active AND deleted_at IS NULL"
                )
                if cur.fetchone()[0] >= max_active:
                    conn.rollback()
                    return None
            cur.execute(
                "INSERT INTO scheduled_tasks (title, prompt, next_at, repeat) "
                "VALUES (%s, %s, %s, %s) RETURNING id",
                (title, prompt, next_at, repeat),
            )
            tid = cur.fetchone()[0]
        conn.commit()
    return tid


def get_scheduled_task(task_id: int) -> Dict[str, Any] | None:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM scheduled_tasks WHERE id = %s AND deleted_at IS NULL", (task_id,)
            )
            row = cur.fetchone()
    return dict(row) if row else None


def list_scheduled_tasks(active_only: bool = False) -> List[Dict[str, Any]]:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM scheduled_tasks WHERE deleted_at IS NULL AND (NOT %s OR active) "
                "ORDER BY next_at, id",
                (active_only,),
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def count_active_scheduled_tasks() -> int:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM scheduled_tasks WHERE active AND deleted_at IS NULL")
            return int(cur.fetchone()[0])


def delete_scheduled_task(task_id: int) -> bool:
    """Soft delete: the row leaves lists and the active cap but keeps its run counter,
    so cancel + recreate cannot reset today's 6-runs cap."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE scheduled_tasks SET deleted_at = now(), active = FALSE "
                "WHERE id = %s AND deleted_at IS NULL",
                (task_id,),
            )
            ok = cur.rowcount > 0
        conn.commit()
    return ok


def set_scheduled_task_active(task_id: int, active: bool, next_at=None,
                              max_active: int | None = None) -> bool:
    """Pause/resume. Resuming with ``max_active`` is cap-checked atomically (False if
    the cap is reached or the task is gone)."""
    with _conn() as conn:
        with conn.cursor() as cur:
            if active and max_active is not None:
                cur.execute("SELECT pg_advisory_xact_lock(%s)", (_SCHED_LOCK_KEY,))
                cur.execute(
                    "SELECT COUNT(*) FROM scheduled_tasks "
                    "WHERE active AND deleted_at IS NULL AND id <> %s",
                    (task_id,),
                )
                if cur.fetchone()[0] >= max_active:
                    conn.rollback()
                    return False
            cur.execute(
                "UPDATE scheduled_tasks SET active = %s, next_at = COALESCE(%s, next_at) "
                "WHERE id = %s AND deleted_at IS NULL",
                (active, next_at, task_id),
            )
            ok = cur.rowcount > 0
        conn.commit()
    return ok


def due_scheduled_tasks(now, limit: int = 20) -> List[Dict[str, Any]]:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM scheduled_tasks WHERE active AND deleted_at IS NULL AND next_at <= %s "
                "ORDER BY next_at, id LIMIT %s",
                (now, limit),
            )
            rows = cur.fetchall()
    return [dict(r) for r in rows]


def scheduled_runs_on(day) -> int:
    """Runs claimed on the local ``day`` across all tasks (the daily cap counter)."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COALESCE(SUM(runs_today), 0) FROM scheduled_tasks WHERE runs_day = %s",
                (day,),
            )
            return int(cur.fetchone()[0])


def claim_scheduled_task(task_id: int, expected_next_at, new_next_at, active: bool,
                         day, count_run: bool = True) -> Dict[str, Any] | None:
    """CAS: move next_at forward (and deactivate a one-shot) only if it still equals
    ``expected_next_at``. Returns the row as it was claimed, or None when another
    tick got there first. ``count_run`` bumps the local-day run counter."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "UPDATE scheduled_tasks SET next_at = %s, active = %s, "
                "runs_today = CASE WHEN NOT %s THEN runs_today "
                "                  WHEN runs_day = %s THEN runs_today + 1 ELSE 1 END, "
                "runs_day = CASE WHEN %s THEN %s ELSE runs_day END "
                "WHERE id = %s AND active AND next_at = %s "
                "RETURNING *",
                (new_next_at, active, count_run, day, count_run, day, task_id,
                 expected_next_at),
            )
            row = cur.fetchone()
        conn.commit()
    return dict(row) if row else None


def finish_scheduled_task(task_id: int, status: str, ran_at=None) -> None:
    """Record the outcome; ``ran_at`` set means the task actually ran (last_run_at)."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE scheduled_tasks SET last_status = %s, "
                "last_run_at = COALESCE(%s, last_run_at) WHERE id = %s",
                (status, ran_at, task_id),
            )
        conn.commit()


def _transition(reminder_id: int, new_status: str, from_statuses, chat_id=None) -> bool:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE reminders SET status = %s WHERE id = %s AND status = ANY(%s) "
                "AND (%s::text IS NULL OR chat_id = %s)",
                (new_status, reminder_id, list(from_statuses), chat_id, chat_id),
            )
            ok = cur.rowcount > 0
        conn.commit()
    return ok


def snooze_reminder(reminder_id: int, until, chat_id: str | None = None) -> bool:
    """Re-deliver ONE occurrence at ``until`` without touching the series schedule.

    Sets snooze_until only (due_at keeps the series anchor); a delivered one-off goes
    back from 'sent' to 'pending'. chat_id=None means no ownership filter.
    """
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE reminders SET status = 'pending', snooze_until = %s "
                "WHERE id = %s AND status IN ('sent', 'pending') "
                "AND (%s::text IS NULL OR chat_id = %s)",
                (until, reminder_id, chat_id, chat_id),
            )
            ok = cur.rowcount > 0
        conn.commit()
    return ok


def complete_reminder(reminder_id: int, chat_id: str | None = None) -> Dict[str, Any] | None:
    """'feito'. One-off -> 'done'. Recurring: only acknowledges this occurrence (status
    and series untouched; a pending snooze for it is dropped). Returns None when there
    is nothing to complete, else {"recurring": bool, "next_due_at": effective next fire
    (recurring only)}. Stopping a series is cancel_reminder's job."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "UPDATE reminders SET status = 'done', snooze_until = NULL "
                "WHERE id = %s AND repeat IS NULL "
                "AND status IN ('pending', 'firing', 'sent') "
                "AND (%s::text IS NULL OR chat_id = %s) RETURNING id",
                (reminder_id, chat_id, chat_id),
            )
            if cur.fetchone():
                conn.commit()
                return {"recurring": False, "next_due_at": None}
            cur.execute(
                "UPDATE reminders SET snooze_until = CASE WHEN status = 'pending' "
                "AND due_at > now() THEN NULL ELSE snooze_until END "
                "WHERE id = %s AND repeat IS NOT NULL "
                "AND status IN ('pending', 'firing', 'sent') "
                "AND (%s::text IS NULL OR chat_id = %s) RETURNING due_at, snooze_until",
                (reminder_id, chat_id, chat_id),
            )
            row = cur.fetchone()
        conn.commit()
    if not row:
        return None
    return {"recurring": True, "next_due_at": row["snooze_until"] or row["due_at"]}


def cancel_reminder(reminder_id: int, chat_id: str | None = None) -> bool:
    return _transition(reminder_id, "cancelled", ("pending", "sent"), chat_id)


def reminder_stats(since, until) -> Dict[str, Any]:
    """Weekly-report numbers: created, fired, late (drift_s > 300), p95 drift, raw drifts."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT count(*) FROM reminders WHERE created_at >= %s AND created_at < %s",
                (since, until),
            )
            created = cur.fetchone()[0]
            cur.execute(
                "SELECT drift_s FROM reminder_fires WHERE fired_at >= %s AND fired_at < %s "
                "ORDER BY drift_s",
                (since, until),
            )
            drifts = [r[0] for r in cur.fetchall()]
    p95 = drifts[min(len(drifts) - 1, int(0.95 * len(drifts)))] if drifts else None
    return {
        "created": created,
        "fired": len(drifts),
        "late": sum(1 for d in drifts if d > 300),
        "p95_drift_s": p95,
        "drifts": drifts,
    }


# Removed with the dev bridge (2026-08-12): create_dev_job, get_dev_job,
# update_dev_job, list_dev_jobs, get_dev_bridge_setting, set_dev_bridge_setting.
# Existing databases keep empty `dev_jobs` and `dev_bridge_state` tables — a
# DROP in _run_migrations() would run on every startup of every install, and
# tidiness is not worth a destructive automatic statement. Drop by hand if you
# want them gone:  DROP TABLE IF EXISTS dev_jobs, dev_bridge_state;


# --- wa_conversation_state (evi-reply-debts) ---------------------------------
# One row per direct WhatsApp conversation. Timestamps only move forward, so a
# webhook redelivery or out-of-order message never regresses the state.

_PREVIEW_MAX = 160


def record_inbound(jid: str, ts, preview: str, msg_id: str) -> None:
    preview = (preview or "")[:_PREVIEW_MAX]
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO wa_conversation_state "
                "(jid, last_in_at, last_in_preview, last_in_id) "
                "VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (jid) DO UPDATE SET "
                "last_in_at = EXCLUDED.last_in_at, "
                "last_in_preview = EXCLUDED.last_in_preview, "
                "last_in_id = EXCLUDED.last_in_id, updated_at = now() "
                "WHERE wa_conversation_state.last_in_at IS NULL "
                "OR EXCLUDED.last_in_at > wa_conversation_state.last_in_at",
                (jid, ts, preview, msg_id),
            )
        conn.commit()


def record_outbound(jid: str, ts, text: str | None = None) -> None:
    """Latest outbound wins: an older message never overwrites a newer preview."""
    preview = " ".join(text.split())[:80] if text else None
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO wa_conversation_state (jid, last_out_at, last_out_preview) "
                "VALUES (%s, %s, %s) "
                "ON CONFLICT (jid) DO UPDATE SET "
                "last_out_preview = CASE WHEN wa_conversation_state.last_out_at IS NULL "
                "OR EXCLUDED.last_out_at >= wa_conversation_state.last_out_at "
                "THEN COALESCE(EXCLUDED.last_out_preview, wa_conversation_state.last_out_preview) "
                "ELSE wa_conversation_state.last_out_preview END, "
                "last_out_at = GREATEST(wa_conversation_state.last_out_at, EXCLUDED.last_out_at), "
                "updated_at = now()",
                (jid, ts, preview),
            )
        conn.commit()


def acknowledge(jid: str, ts) -> None:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO wa_conversation_state (jid, acknowledged_at) VALUES (%s, %s) "
                "ON CONFLICT (jid) DO UPDATE SET "
                "acknowledged_at = GREATEST(wa_conversation_state.acknowledged_at, EXCLUDED.acknowledged_at), "
                "updated_at = now()",
                (jid, ts),
            )
        conn.commit()


def get_state(jid: str) -> Dict[str, Any] | None:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM wa_conversation_state WHERE jid = %s", (jid,))
            row = cur.fetchone()
    return dict(row) if row else None


def list_states() -> List[Dict[str, Any]]:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM wa_conversation_state ORDER BY updated_at DESC")
            return [dict(r) for r in cur.fetchall()]


def _merge_state_cur(cur, src_jid: str, dst_jid: str) -> bool:
    """Fold wa_conversation_state ``src_jid`` into ``dst_jid`` inside the caller's transaction."""
    cur.execute(
        "SELECT last_in_at, last_in_preview, last_in_id, last_out_at, acknowledged_at, last_out_preview "
        "FROM wa_conversation_state WHERE jid = %s FOR UPDATE",
        (src_jid,),
    )
    src = cur.fetchone()
    if not src:
        return False
    t = "wa_conversation_state"
    cur.execute(
        f"INSERT INTO {t} "  # noqa: S608 — `t` is the module-local constant table name; values are bound params
        "(jid, last_in_at, last_in_preview, last_in_id, last_out_at, acknowledged_at, last_out_preview) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (jid) DO UPDATE SET "
        f"last_out_preview = CASE WHEN EXCLUDED.last_out_at IS NOT NULL AND "
        f"({t}.last_out_at IS NULL OR EXCLUDED.last_out_at > {t}.last_out_at) "
        f"THEN COALESCE(EXCLUDED.last_out_preview, {t}.last_out_preview) "
        f"ELSE COALESCE({t}.last_out_preview, EXCLUDED.last_out_preview) END, "
        f"last_in_preview = CASE WHEN EXCLUDED.last_in_at IS NOT NULL AND "
        f"({t}.last_in_at IS NULL OR EXCLUDED.last_in_at > {t}.last_in_at) "
        f"THEN EXCLUDED.last_in_preview ELSE {t}.last_in_preview END, "
        f"last_in_id = CASE WHEN EXCLUDED.last_in_at IS NOT NULL AND "
        f"({t}.last_in_at IS NULL OR EXCLUDED.last_in_at > {t}.last_in_at) "
        f"THEN EXCLUDED.last_in_id ELSE {t}.last_in_id END, "
        f"last_in_at = GREATEST({t}.last_in_at, EXCLUDED.last_in_at), "
        f"last_out_at = GREATEST({t}.last_out_at, EXCLUDED.last_out_at), "
        f"acknowledged_at = GREATEST({t}.acknowledged_at, EXCLUDED.acknowledged_at), "
        "updated_at = now()",
        (dst_jid, *src),
    )
    cur.execute("DELETE FROM wa_conversation_state WHERE jid = %s", (src_jid,))
    return True


def merge_conversation_state(src_jid: str, dst_jid: str) -> bool:
    """Fold the ``src_jid`` row into ``dst_jid`` (later timestamps win) and drop src.

    One transaction: src is locked (FOR UPDATE), the upsert into dst takes dst's row
    lock and computes GREATEST in SQL, so a concurrent record_inbound/outbound is
    never overwritten. Preview/id follow the later ``last_in_at``. Returns False when
    there was no src row.
    """
    if src_jid == dst_jid:
        return False
    with _conn() as conn:
        with conn.cursor() as cur:
            merged = _merge_state_cur(cur, src_jid, dst_jid)
        conn.commit()
    return merged


def list_awaiting_candidates(now, min_age, max_age, limit: int = 200) -> List[Dict[str, Any]]:
    """Conversations where the user spoke last (``last_out_at`` newer than ``last_in_at``),
    aged between ``min_age`` and ``max_age`` (timedeltas) relative to ``now``, oldest first.
    The request/closing filter and dismissals are applied by the caller."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT jid, last_in_at, last_out_at FROM wa_conversation_state "
                "WHERE last_out_at IS NOT NULL "
                "AND last_out_at > COALESCE(last_in_at, '-infinity') "
                "AND last_out_at <= %s AND last_out_at >= %s "
                "ORDER BY last_out_at ASC LIMIT %s",
                (now - min_age, now - max_age, limit),
            )
            return [dict(r) for r in cur.fetchall()]


def dismiss_awaiting(jid: str, out_at) -> None:
    """"Ignore" for one outbound message: a newer one (different ``out_at``) reopens it."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO awaiting_dismissed (jid, out_at) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING",
                (jid, out_at),
            )
        conn.commit()


def is_awaiting_dismissed(jid: str, out_at) -> bool:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM awaiting_dismissed WHERE jid = %s AND out_at = %s", (jid, out_at)
            )
            return cur.fetchone() is not None


def list_debt_candidates(now, min_age, max_age, limit: int = 200) -> List[Dict[str, Any]]:
    """Conversations whose last inbound is unanswered and unacknowledged, aged
    between ``min_age`` and ``max_age`` (timedeltas) relative to ``now``.
    Oldest first. The closing-message filter is applied by the caller."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT jid, last_in_at, last_in_preview, last_in_id, last_out_at, last_out_preview, "
                "judge_in_id, judge_needs_reply, judge_at "
                "FROM wa_conversation_state "
                "WHERE last_in_at IS NOT NULL "
                "AND last_in_at > COALESCE(last_out_at, '-infinity') "
                "AND last_in_at > COALESCE(acknowledged_at, '-infinity') "
                "AND last_in_at <= %s AND last_in_at >= %s "
                "ORDER BY last_in_at ASC LIMIT %s",
                (now - min_age, now - max_age, limit),
            )
            return [dict(r) for r in cur.fetchall()]


def set_debt_verdict(jid: str, in_id: str, needs_reply: bool) -> bool:
    """Store the LLM debt verdict for the inbound ``in_id``. A newer inbound message
    (different ``last_in_id``) invalidates it: then nothing is written, returns False."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE wa_conversation_state SET judge_in_id = %s, judge_needs_reply = %s, "
                "judge_at = now() WHERE jid = %s AND last_in_id = %s",
                (in_id, bool(needs_reply), jid, in_id),
            )
            ok = cur.rowcount > 0
        conn.commit()
    return ok


def action_rates_by_type(since, until, debt_hours: float) -> Dict[str, Dict[str, int]]:
    """Counts only (no text): shown / acted per item type for the weekly report.

    reply_debt: conversations whose last inbound fell in [since, until) and was
    still unanswered ``debt_hours`` later (so it became a debt); acted = answered
    (last_out_at > last_in_at) or acknowledged since. Uses CURRENT state, so a
    conversation that got a newer inbound later drops out of the older week.
    promise: type='promise' created in the week; acted = done/dismissed/scheduled.
    dated: other types, not 'undated', not evi-test; acted = scheduled/confirmed.
    """
    out: Dict[str, Dict[str, int]] = {}
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*), COUNT(*) FILTER (WHERE "
                "last_out_at > last_in_at OR acknowledged_at >= last_in_at) "
                "FROM wa_conversation_state "
                "WHERE last_in_at >= %s AND last_in_at < %s "
                "AND last_in_at + make_interval(secs => %s) <= LEAST(%s, now()) "
                "AND (last_out_at IS NULL OR last_out_at <= last_in_at "
                "OR last_out_at > last_in_at + make_interval(secs => %s))",
                (since, until, debt_hours * 3600, until, debt_hours * 3600),
            )
            shown, acted = cur.fetchone()
            out["reply_debt"] = {"shown": int(shown), "acted": int(acted)}
            cur.execute(
                "SELECT COUNT(*), COUNT(*) FILTER (WHERE status IN ('done','dismissed','scheduled')) "
                "FROM pending_commitments WHERE type = 'promise' AND source <> 'evi-test' "
                "AND status <> 'needs_eval' AND confirmed_via IS DISTINCT FROM 'auto-eval' "
                "AND created_at >= %s AND created_at < %s",
                (since, until),
            )
            shown, acted = cur.fetchone()
            out["promise"] = {"shown": int(shown), "acted": int(acted)}
            cur.execute(
                "SELECT COUNT(*), COUNT(*) FILTER (WHERE status = 'scheduled') "
                "FROM pending_commitments WHERE type <> 'promise' AND status <> 'undated' "
                "AND status <> 'needs_eval' AND confirmed_via IS DISTINCT FROM 'auto-eval' "
                "AND source <> 'evi-test' AND created_at >= %s AND created_at < %s",
                (since, until),
            )
            shown, acted = cur.fetchone()
            out["dated"] = {"shown": int(shown), "acted": int(acted)}
    return out


# --- wa_jid_alias (evi-contact-knowledge §9) ---------------------------------
# WhatsApp delivers one person as ``…@lid`` and ``…@s.whatsapp.net``; the pair
# comes from key.remoteJidAlt. contact_identity.canonical_jid reads it.


def upsert_jid_alias(lid: str, phone_jid: str) -> None:
    """Last writer wins (Evolution is authoritative); a changed phone is logged."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT phone_jid FROM wa_jid_alias WHERE lid = %s", (lid,))
            prev = cur.fetchone()
            cur.execute(
                "INSERT INTO wa_jid_alias (lid, phone_jid) VALUES (%s, %s) "
                "ON CONFLICT (lid) DO UPDATE SET phone_jid = EXCLUDED.phone_jid, seen_at = now()",
                (lid, phone_jid),
            )
        conn.commit()
    if prev and prev[0] != phone_jid:
        from services.soft_fail import soft_fail

        tail = lambda j: "…" + j.split("@", 1)[0][-4:]  # noqa: E731 (no PII beyond 4 digits)
        soft_fail(
            "db.upsert_jid_alias",
            RuntimeError(f"alias {tail(lid)} remapped {tail(prev[0])} -> {tail(phone_jid)}"),
        )


def get_jid_alias(lid: str) -> str | None:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT phone_jid FROM wa_jid_alias WHERE lid = %s", (lid,))
            row = cur.fetchone()
    return row[0] if row else None


def list_jid_aliases() -> List[Dict[str, Any]]:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT lid, phone_jid, seen_at FROM wa_jid_alias ORDER BY seen_at DESC")
            return [dict(r) for r in cur.fetchall()]


def list_lids_for_phone(phone_jid: str) -> List[str]:
    """Every ``@lid`` with a learned alias to this phone JID."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT lid FROM wa_jid_alias WHERE phone_jid = %s", (phone_jid,))
            return [r[0] for r in cur.fetchall()]


def list_dup_pairs(limit: int = 200) -> List[Dict[str, Any]]:
    """Duplicate pairs: every person row with ``dup_of`` set that still has its canonical row.
    Each item is ``{"keep": {jid, label, kind}, "drop": {...}}`` (keep = canonical row,
    drop = the duplicate), newest duplicate first."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT d.jid AS d_jid, d.display_name AS d_name, d.whatsapp_label AS d_label, d.kind AS d_kind, "
                "k.jid AS k_jid, k.display_name AS k_name, k.whatsapp_label AS k_label, k.kind AS k_kind "
                "FROM whatsapp_contacts d JOIN whatsapp_contacts k ON k.jid = d.dup_of "
                "WHERE d.dup_of IS NOT NULL AND d.jid <> k.jid "
                "AND COALESCE(d.kind, '') <> 'group' AND COALESCE(k.kind, '') <> 'group' "
                "AND NOT EXISTS (SELECT 1 FROM wa_jid_alias a WHERE a.lid = d.jid AND a.phone_jid = k.jid) "
                "ORDER BY d.updated_at DESC NULLS LAST, d.jid LIMIT %s",
                (limit,),
            )
            rows = cur.fetchall()
    return [
        {
            "keep": {"jid": r["k_jid"], "label": (r["k_name"] or r["k_label"] or ""), "kind": r["k_kind"]},
            "drop": {"jid": r["d_jid"], "label": (r["d_name"] or r["d_label"] or ""), "kind": r["d_kind"]},
        }
        for r in rows
    ]


def merge_contact_rows(keep_jid: str, drop_jid: str) -> Dict[str, Any]:
    """Fold the duplicate contact ``drop_jid`` into ``keep_jid`` in ONE transaction.

    Both ``whatsapp_contacts`` rows are locked (FOR UPDATE, jid order) together with the two
    policy rows; the pair must still be a duplicate (``drop.dup_of == keep``), neither a
    group, and neither an alias of something else, otherwise nothing changes and
    ``{"status": "changed"}`` is returned. Moves wa_conversation_state (later timestamps win),
    pending_commitments.source_chat and awaiting_dismissed to keep; folds contact_policy by
    the ``merge_alias`` rule (most restrictive wins, missing row = allowed, ``purged_at`` =
    latest) and removes drop's; keep's aliases are the union (drop's names included), notes
    are concatenated, and keep's name is never changed unless it has none and drop's
    ``name_source`` is exactly 'user' (then keep inherits it). The drop row is DELETED; ``wa_jid_alias`` maps
    drop -> keep (the ``lid`` column holds any non-canonical JID; aliases that pointed at drop
    are repointed to keep). Any exception rolls the whole thing back."""
    first, second = sorted((keep_jid, drop_jid))
    moved: Dict[str, int] = {}
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM whatsapp_contacts WHERE jid IN (%s, %s) ORDER BY jid FOR UPDATE",
                (first, second),
            )
            rows = {r["jid"]: dict(r) for r in cur.fetchall()}
            keep, drop = rows.get(keep_jid), rows.get(drop_jid)
            if (
                not keep or not drop or keep_jid == drop_jid
                or drop.get("dup_of") != keep_jid
                or "group" in (keep.get("kind"), drop.get("kind"))
            ):
                conn.rollback()
                return {"status": "changed"}
            cur.execute("SELECT lid, phone_jid FROM wa_jid_alias WHERE lid IN (%s, %s)", (keep_jid, drop_jid))
            al = {r["lid"]: r["phone_jid"] for r in cur.fetchall()}
            if keep_jid in al or al.get(drop_jid, keep_jid) != keep_jid:
                conn.rollback()
                return {"status": "changed"}
            cur.execute(
                "SELECT * FROM contact_policy WHERE jid IN (%s, %s) ORDER BY jid FOR UPDATE",
                (first, second),
            )
            pol = {r["jid"]: dict(r) for r in cur.fetchall()}
            # --- whatsapp_contacts ---
            names = [keep.get("display_name"), keep.get("whatsapp_label")]
            aliases = list(keep.get("aliases") or [])
            for extra in [*(drop.get("aliases") or []), drop.get("display_name"), drop.get("whatsapp_label")]:
                if extra and extra not in aliases and extra not in names:
                    aliases.append(extra)
            kn, dn = (keep.get("notes") or "").strip(), (drop.get("notes") or "").strip()
            notes = kn if not dn or dn == kn else (f"{kn}\n{dn}" if kn else dn)
            display, source = keep.get("display_name"), keep.get("name_source")
            if not (display or "").strip() and (drop.get("display_name") or "").strip() and (
                drop.get("name_source") == "user"  # NULL does not count as the user's
            ):
                display, source = drop["display_name"], "user"
            cur.execute(
                "UPDATE whatsapp_contacts SET aliases = %s::jsonb, notes = %s, display_name = %s, name_source = %s, "
                "whatsapp_label = COALESCE(whatsapp_label, %s), phone = COALESCE(phone, %s), updated_at = now() "
                "WHERE jid = %s",
                (json.dumps(aliases), notes or None, display, source, drop.get("whatsapp_label"),
                 drop.get("phone"), keep_jid),
            )
            cur.execute("UPDATE whatsapp_contacts SET dup_of = %s WHERE dup_of = %s AND jid <> %s",
                        (keep_jid, drop_jid, keep_jid))
            cur.execute("DELETE FROM whatsapp_contacts WHERE jid = %s", (drop_jid,))
            # --- conversation state, commitments, dismissals ---
            with conn.cursor() as plain:  # same transaction; the helper unpacks a tuple row
                moved["wa_conversation_state"] = int(_merge_state_cur(plain, drop_jid, keep_jid))
            cur.execute("UPDATE pending_commitments SET source_chat = %s WHERE source_chat = %s",
                        (keep_jid, drop_jid))
            moved["pending_commitments"] = cur.rowcount
            cur.execute(
                "INSERT INTO awaiting_dismissed (jid, out_at, created_at) "
                "SELECT %s, out_at, created_at FROM awaiting_dismissed WHERE jid = %s "
                "ON CONFLICT (jid, out_at) DO NOTHING",
                (keep_jid, drop_jid),
            )
            cur.execute("DELETE FROM awaiting_dismissed WHERE jid = %s", (drop_jid,))
            moved["awaiting_dismissed"] = cur.rowcount
            # --- policy: most restrictive wins ---
            moved["contact_policy"] = 0
            if drop_jid in pol:
                kp, dp = pol.get(keep_jid), pol[drop_jid]
                ingest = bool(dp["ingest"]) and (bool(kp["ingest"]) if kp else True)
                send = bool(dp["send"]) and (bool(kp["send"]) if kp else True)
                label = (kp or {}).get("label") or dp.get("label")
                stamps = [x["purged_at"] for x in (kp, dp) if x and x.get("purged_at")]
                cur.execute(
                    "INSERT INTO contact_policy (jid, kind, ingest, send, label, updated_by, purged_at) "
                    "VALUES (%s, 'direct', %s, %s, %s, 'contact-merge', %s) "
                    "ON CONFLICT (jid) DO UPDATE SET ingest = EXCLUDED.ingest, send = EXCLUDED.send, "
                    "label = EXCLUDED.label, purged_at = EXCLUDED.purged_at, "
                    "updated_at = now(), updated_by = EXCLUDED.updated_by",
                    (keep_jid, ingest, send, label, max(stamps) if stamps else None),
                )
                cur.execute("DELETE FROM contact_policy WHERE jid = %s", (drop_jid,))
                moved["contact_policy"] = 1
            # --- identity: drop -> keep ---
            cur.execute("UPDATE wa_jid_alias SET phone_jid = %s WHERE phone_jid = %s", (keep_jid, drop_jid))
            cur.execute(
                "INSERT INTO wa_jid_alias (lid, phone_jid) VALUES (%s, %s) "
                "ON CONFLICT (lid) DO UPDATE SET phone_jid = EXCLUDED.phone_jid, seen_at = now()",
                (drop_jid, keep_jid),
            )
        conn.commit()
    return {"status": "merged", "moved": moved}


def purge_contact_rows(
    jids: List[str], stamp_jid: str | None = None, stamp_kind: str = "direct"
) -> Dict[str, int]:
    """Delete a contact's rows (any of ``jids``) from wa_conversation_state (judge_* verdicts
    included), pending_commitments (source_chat) and awaiting_dismissed, in ONE transaction.

    contact_policy and whatsapp_contacts rows are kept; instead ``purged_at`` is stamped on
    the contact's policy rows (same transaction), so replays of the webhook log skip what
    came before. With no row at all and ``stamp_jid`` given, a default direct row is created
    to carry the stamp. Returns rows deleted per table."""
    jids = [j for j in dict.fromkeys(jids) if j]
    out = {"wa_conversation_state": 0, "pending_commitments": 0, "awaiting_dismissed": 0}
    if not jids:
        return out
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM wa_conversation_state WHERE jid = ANY(%s)", (jids,))
            out["wa_conversation_state"] = cur.rowcount
            cur.execute("DELETE FROM pending_commitments WHERE source_chat = ANY(%s)", (jids,))
            out["pending_commitments"] = cur.rowcount
            cur.execute("DELETE FROM awaiting_dismissed WHERE jid = ANY(%s)", (jids,))
            out["awaiting_dismissed"] = cur.rowcount
            cur.execute("UPDATE contact_policy SET purged_at = now() WHERE jid = ANY(%s)", (jids,))
            if cur.rowcount == 0 and stamp_jid and stamp_kind == "direct":
                cur.execute(
                    "INSERT INTO contact_policy (jid, kind, ingest, send, updated_by, purged_at) "
                    "VALUES (%s, 'direct', TRUE, TRUE, 'purge', now()) "
                    "ON CONFLICT (jid) DO UPDATE SET purged_at = now()",
                    (stamp_jid,),
                )
        conn.commit()
    return out


# --- contact_policy (evi-contact-policy) --------------------------------------
# No row = the per-kind default (services.contact_policy); rows are exceptions.


def get_contact_policy(jid: str) -> Dict[str, Any] | None:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM contact_policy WHERE jid = %s", (jid,))
            row = cur.fetchone()
    return dict(row) if row else None


def upsert_contact_policy(
    jid: str,
    kind: str,
    ingest: bool,
    send: bool,
    *,
    label: str | None = None,
    updated_by: str | None = None,
    only_if_missing: bool = False,
) -> bool:
    """Write one row; with ``only_if_missing`` an existing row is left alone. True if written."""
    if only_if_missing:
        conflict = "ON CONFLICT (jid) DO NOTHING"
    else:
        conflict = (
            "ON CONFLICT (jid) DO UPDATE SET kind = EXCLUDED.kind, ingest = EXCLUDED.ingest, "
            "send = EXCLUDED.send, label = COALESCE(EXCLUDED.label, contact_policy.label), "
            "updated_at = now(), updated_by = EXCLUDED.updated_by"
        )
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO contact_policy (jid, kind, ingest, send, label, updated_by) "  # noqa: S608 — `conflict` is one of two literal fragments chosen in code; values are bound via %s
                f"VALUES (%s, %s, %s, %s, %s, %s) {conflict}",
                (jid, kind, ingest, send, label, updated_by),
            )
            written = cur.rowcount > 0
        conn.commit()
    return written


def delete_contact_policy(jid: str) -> bool:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM contact_policy WHERE jid = %s", (jid,))
            deleted = cur.rowcount > 0
        conn.commit()
    return deleted


def list_contact_policies() -> List[Dict[str, Any]]:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM contact_policy ORDER BY kind, jid")
            return [dict(r) for r in cur.fetchall()]


# --- study calendar (evi-study-calendar) ----------------------------------------

_SESSION_STATUSES = ("draft", "published", "removed")


def upsert_study_session(key: str, date, start_time, end_time, discipline: str, kind: str,
                         description: str = "", location: str = "", row_hash: str = "",
                         status: str | None = None) -> None:
    """Insert or update the content of a class. ``status`` None keeps the stored status
    (``draft`` on insert); event_id/calendar_id are only touched by ``set_study_session_event``."""
    if status is not None and status not in _SESSION_STATUSES:
        raise ValueError(f"invalid study session status: {status!r}")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO study_sessions (key, date, start_time, end_time, discipline, kind, "
                "description, location, row_hash, status) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, 'draft')) "
                "ON CONFLICT (key) DO UPDATE SET date = EXCLUDED.date, "
                "start_time = EXCLUDED.start_time, end_time = EXCLUDED.end_time, "
                "discipline = EXCLUDED.discipline, kind = EXCLUDED.kind, "
                "description = EXCLUDED.description, location = EXCLUDED.location, "
                "row_hash = EXCLUDED.row_hash, "
                # a revived (removed) class never inherits the old event id
                "event_id = CASE WHEN study_sessions.status = 'removed' THEN NULL "
                "ELSE study_sessions.event_id END, "
                "calendar_id = CASE WHEN study_sessions.status = 'removed' THEN NULL "
                "ELSE study_sessions.calendar_id END, "
                "status = COALESCE(%s, study_sessions.status), updated_at = now()",
                (key, date, start_time or None, end_time or None, discipline, kind,
                 description, location, row_hash, status, status),
            )
        conn.commit()


def list_study_sessions(statuses=None, date_from=None, date_to=None) -> List[Dict[str, Any]]:
    """Classes ordered by date/start; ``statuses`` None means every status."""
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM study_sessions "
                "WHERE (%s::text[] IS NULL OR status = ANY(%s::text[])) "
                "AND (%s::date IS NULL OR date >= %s::date) "
                "AND (%s::date IS NULL OR date <= %s::date) "
                "ORDER BY date, start_time NULLS FIRST, key",
                (list(statuses) if statuses else None, list(statuses) if statuses else None,
                 date_from, date_from, date_to, date_to),
            )
            return [dict(r) for r in cur.fetchall()]


def get_study_session(key: str) -> Dict[str, Any] | None:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM study_sessions WHERE key = %s", (key,))
            row = cur.fetchone()
            return dict(row) if row else None


def set_study_session_status(key: str, status: str) -> bool:
    if status not in _SESSION_STATUSES:
        raise ValueError(f"invalid study session status: {status!r}")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE study_sessions SET status = %s, updated_at = now(), "
                "event_id = CASE WHEN %s = 'removed' THEN NULL ELSE event_id END, "
                "calendar_id = CASE WHEN %s = 'removed' THEN NULL ELSE calendar_id END "
                "WHERE key = %s",
                (status, status, status, key),
            )
            changed = cur.rowcount > 0
        conn.commit()
    return changed


def set_study_session_event(key: str, event_id: str | None, calendar_id: str | None) -> bool:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE study_sessions SET event_id = %s, calendar_id = %s, updated_at = now() "
                "WHERE key = %s",
                (event_id, calendar_id, key),
            )
            changed = cur.rowcount > 0
        conn.commit()
    return changed


def delete_study_session(key: str) -> bool:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM study_sessions WHERE key = %s", (key,))
            deleted = cur.rowcount > 0
        conn.commit()
    return deleted


def add_study_material(sha256: str, path: str, kind: str, discipline: str | None = None,
                       session_key: str | None = None, size_bytes: int | None = None,
                       source: str | None = None, indexed: str = "pendente") -> int | None:
    """Register a file; returns the new id, or None when the sha256 is already stored."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO study_material (session_key, discipline, kind, path, sha256, "
                "size_bytes, source, indexed) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (sha256) DO NOTHING RETURNING id",
                (session_key, discipline, kind, path, sha256, size_bytes, source, indexed),
            )
            row = cur.fetchone()
        conn.commit()
    return row[0] if row else None


def list_study_material(session_key: str | None = None, discipline: str | None = None,
                        indexed: str | None = None) -> List[Dict[str, Any]]:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM study_material "
                "WHERE (%s::text IS NULL OR session_key = %s) "
                "AND (%s::text IS NULL OR discipline = %s) "
                "AND (%s::text IS NULL OR indexed = %s) ORDER BY id",
                (session_key, session_key, discipline, discipline, indexed, indexed),
            )
            return [dict(r) for r in cur.fetchall()]


def get_study_material_by_sha(sha256: str) -> Dict[str, Any] | None:
    with _conn() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM study_material WHERE sha256 = %s", (sha256,))
            row = cur.fetchone()
            return dict(row) if row else None


def set_study_material_indexed(material_id: int, indexed: str) -> bool:
    if indexed not in ("pendente", "indexado", "sem_indice"):
        raise ValueError(f"invalid indexed state: {indexed!r}")
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE study_material SET indexed = %s WHERE id = %s",
                        (indexed, material_id))
            changed = cur.rowcount > 0
        conn.commit()
    return changed


def create_study_pending(pending_id: str, kind: str, payload: Dict[str, Any], chat_id: str,
                         ttl_seconds: int) -> None:
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO study_pending (id, kind, payload, chat_id, expires_at) "
                "VALUES (%s, %s, %s, %s, now() + make_interval(secs => %s))",
                (pending_id, kind, psycopg2.extras.Json(payload), str(chat_id), int(ttl_seconds)),
            )
        conn.commit()


def consume_study_pending(pending_id: str, chat_id: str,
                          accept=None) -> Dict[str, Any] | None:
    """Single-use, atomic: the first caller for the right chat before expiry gets
    ``{"kind", "payload"}``; every later/other/expired call gets None.

    ``accept`` (optional) is a list of ``"kind:step"`` specs (step = ``payload->>'step'``,
    empty when absent). A pending whose kind/step is not listed is NOT consumed, so a wrong
    button never destroys the legitimate confirmation."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE study_pending SET consumed_at = now() "
                "WHERE id = %s AND chat_id = %s AND consumed_at IS NULL AND expires_at > now() "
                "AND (%s::text[] IS NULL OR (kind || ':' || COALESCE(payload->>'step', '')) "
                "= ANY(%s::text[])) "
                "RETURNING payload, kind",
                (pending_id, str(chat_id), list(accept) if accept else None,
                 list(accept) if accept else None),
            )
            row = cur.fetchone()
        conn.commit()
    return {"kind": row[1], "payload": row[0]} if row else None


def create_study_reminder(session_key: str, tag: str, text: str, due_at, chat_id: str) -> int | None:
    """Reminder for a class (``created_from='study'``), at most once per (session, tag):
    the marker row is claimed first, so a re-import or a re-tap never duplicates it.
    Returns the reminder id, or None when it already existed."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO study_reminders (session_key, tag) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING",
                (session_key, tag),
            )
            if cur.rowcount == 0:
                conn.commit()
                return None
            cur.execute(
                "INSERT INTO reminders (text, due_at, repeat, chat_id, created_from) "
                "VALUES (%s, %s, NULL, %s, 'study') RETURNING id",
                (text, due_at, str(chat_id)),
            )
            rid = cur.fetchone()[0]
            cur.execute(
                "UPDATE study_reminders SET reminder_id = %s WHERE session_key = %s AND tag = %s",
                (rid, session_key, tag),
            )
        conn.commit()
    return rid


def transfer_study_event(old_key: str, new_key: str) -> bool:
    """Move the Google event of a rescheduled class from ``old_key`` to ``new_key`` in ONE
    transaction: the new row gets ``event_id``/``calendar_id`` and the old row becomes
    ``removed`` with both NULL, so no two rows ever hold the same event. False when the old
    row has no event or either row is missing (nothing changes)."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT event_id, calendar_id FROM study_sessions WHERE key = %s "
                        "FOR UPDATE", (old_key,))
            row = cur.fetchone()
            if not row or not row[0]:
                conn.rollback()
                return False
            cur.execute(
                "UPDATE study_sessions SET event_id = %s, calendar_id = %s, updated_at = now() "
                "WHERE key = %s", (row[0], row[1], new_key))
            if cur.rowcount == 0:
                conn.rollback()
                return False
            cur.execute(
                "UPDATE study_sessions SET event_id = NULL, calendar_id = NULL, "
                "status = 'removed', updated_at = now() WHERE key = %s", (old_key,))
        conn.commit()
    return True


def cancel_study_reminders(session_key: str) -> int:
    """Cancel the PENDING reminders made for a class, then drop the markers of those that
    were handled. A reminder whose cancel failed keeps its marker (never a pending reminder
    without marker). Returns how many reminders were cancelled."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT tag, reminder_id FROM study_reminders WHERE session_key = %s",
                        (session_key,))
            rows = cur.fetchall()
    cancelled = 0
    for tag, rid in rows:
        if rid is not None:
            try:
                cancelled += 1 if cancel_reminder(rid) else 0
            except Exception:  # noqa: BLE001 — keep the marker, try again on a later cancel
                continue
        with _conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM study_reminders WHERE session_key = %s AND tag = %s",
                            (session_key, tag))
            conn.commit()
    return cancelled


def invalidate_study_pending(chat_id: str, kinds) -> int:
    """Mark as consumed the unconsumed pendings of ``kinds`` for this chat (a newer import
    supersedes older buttons)."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE study_pending SET consumed_at = now() "
                "WHERE chat_id = %s AND kind = ANY(%s) AND consumed_at IS NULL",
                (str(chat_id), list(kinds)),
            )
            n = cur.rowcount
        conn.commit()
    return n


def purge_expired_study_pending(keep_consumed_days: int = 7) -> int:
    """Delete expired rows and consumed rows older than ``keep_consumed_days``."""
    with _conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM study_pending WHERE expires_at <= now() "
                "OR (consumed_at IS NOT NULL AND consumed_at < now() - make_interval(days => %s))",
                (int(keep_consumed_days),),
            )
            n = cur.rowcount
        conn.commit()
    return n
