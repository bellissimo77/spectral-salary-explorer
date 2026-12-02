"""Calendar worker for the live workspace. Dates in the queue use Moscow time."""
import fcntl
import json
from contextlib import contextmanager, nullcontext
from datetime import datetime, time, timedelta
from pathlib import Path
from threading import Event
from zoneinfo import ZoneInfo

from .storage import connect, next_month, pack

ZONE = ZoneInfo("Europe/Moscow")
COLLECT_AT = time(8, 30)
MAX_ATTEMPTS = 3
RETRY_DELAYS = (timedelta(minutes=30), timedelta(hours=2))


def moscow(value=None):
    if value is None:
        return datetime.now(ZONE)
    if value.tzinfo is None:
        value = value.replace(tzinfo=ZONE)
    return value.astimezone(ZONE)


def _stamp(value):
    return value.isoformat(timespec="seconds")


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS worker_slots (
        kind TEXT NOT NULL, period TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL,
        started TEXT NOT NULL, finished TEXT, retry_at TEXT, detail TEXT NOT NULL,
        PRIMARY KEY(kind, period)
    )""")


@contextmanager
def process_lock(db, name="worker"):
    # The OS releases flock when the worker dies or a laptop shuts down. SQLite
    # stores completed slots; the file lock covers both HTTP reads and commits.
    db_path = Path(db.execute("PRAGMA database_list").fetchone()[2])
    with db_path.with_name(db_path.name + "." + name + ".lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            try:
                yield True
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)


def _daily_slot(at):
    planned = datetime.combine(at.date(), COLLECT_AT, ZONE)
    if planned > at:
        planned -= timedelta(days=1)
    return planned


def _due_month(db, at):
    published = db.execute("SELECT MAX(month) FROM snapshots WHERE area='live'").fetchone()[0]
    target = next_month(published)
    due = datetime.fromisoformat(target + "-01T09:00:00").replace(tzinfo=ZONE)
    return target, due


def _begin(db, kind, period, at):
    row = db.execute("SELECT * FROM worker_slots WHERE kind=? AND period=?", (kind, period)).fetchone()
    attempts = 0
    if row:
        attempts = row["attempts"]
        if row["state"] == "done":
            return None, {"status": "done", "period": period}
        if row["retry_at"] and at < datetime.fromisoformat(row["retry_at"]):
            return None, {"status": row["state"], "period": period, "next_attempt": row["retry_at"]}
        if row["state"] == "exhausted":
            # A daily slot gets a fresh budget on the next date. A monthly job
            # stays due until prepared; an unattended transient failure may
            # start a fresh group of attempts on the next actual day.
            if kind == "daily" or row["started"][:10] == at.date().isoformat():
                return None, {"status": "exhausted", "period": period, "next_attempt": row["retry_at"]}
            attempts = 0
    attempts += 1
    db.execute("""INSERT INTO worker_slots VALUES(?,?,'running',?,?,NULL,NULL,'')
        ON CONFLICT(kind,period) DO UPDATE SET state='running',attempts=excluded.attempts,
        started=excluded.started,finished=NULL,retry_at=NULL,detail=''""",
        (kind, period, attempts, _stamp(at)))
    db.commit()
    return attempts, None


def _finish(db, kind, period, at, attempts, status, result, earliest=None):
    retry_at = None
    if status == "retry":
        if attempts < MAX_ATTEMPTS:
            retry_at = earliest or (at + RETRY_DELAYS[attempts-1])
        else:
            status = "exhausted"
            retry_at = datetime.combine(at.date()+timedelta(days=1), COLLECT_AT, ZONE)
    if status == "exhausted" and not retry_at:
        retry_at = datetime.combine(at.date()+timedelta(days=1), COLLECT_AT, ZONE)
    db.execute("""UPDATE worker_slots SET state=?, finished=?, retry_at=?, detail=?
        WHERE kind=? AND period=?""", (status, _stamp(at), _stamp(retry_at) if retry_at else None,
                                      pack(result), kind, period))
    db.commit()
    return {"period": period, "status": status, "attempts": attempts,
            "next_attempt": _stamp(retry_at) if retry_at else None, "result": result}


def _source_recovery(db,period,at):
    """Recognize repairs made by a targeted scan without fetching healthy sources again."""
    slot=db.execute("select * from worker_slots where kind='daily' and period=?",(period,)).fetchone()
    if not slot or slot["state"] not in ("retry","exhausted"):return False
    results=json.loads(slot["detail"] or "[]")
    failed=[r.get("source") for r in results if not r.get("ok") or r.get("status")=="running"]
    if not failed or not all(failed):return False
    recovered={}
    for label in failed:
        last=db.execute("select attempted,outcome from feed_runs where area='live' and label=? order by id desc limit 1",(label,)).fetchone()
        if not last or last["outcome"] not in ("changes","no_new") or datetime.fromisoformat(last["attempted"])<=datetime.fromisoformat(slot["started"]):
            return False
        recovered[label]=last["attempted"]
    db.execute("""update worker_slots set state='done',finished=?,retry_at=null,detail=?
                  where kind='daily' and period=?""",(_stamp(at),pack({"initial_results":results,"recovered":recovered}),period))
    db.commit()
    return True


def _collect_day(db, at, collector, finished_at):
    period = _daily_slot(at).date().isoformat()
    if _source_recovery(db,period,at):return {"status":"done","period":period,"recovered":True}
    attempts, recorded = _begin(db, "daily", period, at)
    if recorded:
        return recorded
    earliest = None
    try:
        # Use the actual observation date, even after a missed calendar trigger.
        results = collector(asof=at)
        failures = [r for r in results if not r.get("ok") or r.get("status") == "running"]
        retriable = [r for r in failures if r.get("retryable", r.get("status") not in {"format","format_changed","schema_changed"})]
        retry_times = [moscow(datetime.fromisoformat(r["next_attempt"])) for r in retriable if r.get("next_attempt")]
        if retry_times:
            earliest = min(retry_times)
        status = "retry" if retriable else ("exhausted" if failures else "done")
    except Exception as exc:
        results, status = [{"ok":False,"detail":str(exc)}], "retry"
    return _finish(db, "daily", period, finished_at(), attempts, status, results, earliest)


def _prepare(db, at, preparer, finished_at):
    target, due = _due_month(db, at)
    if due > at:
        return {"period": target, "status": "early", "next_attempt": _stamp(due)}
    open_draft = db.execute("SELECT month FROM drafts WHERE area='live'").fetchone()
    if open_draft and open_draft["month"] != target:
        return {"period": target, "status": "blocked", "detail": f"Открыт черновик за {open_draft['month']}"}
    attempts, recorded = _begin(db, "monthly", target, at)
    if recorded:
        return recorded
    try:
        info = preparer(month=target, at=at)
        if info["status"] in {"prepared", "existing"}:
            status = "done"
        elif info["status"] == "blocked":
            status = "blocked"
        else:
            status = "retry"
    except Exception as exc:
        info, status = {"detail":str(exc)}, "retry"
    return _finish(db, "monthly", target, finished_at(), attempts, status, info)


def tick(at=None, collector=None, preparer=None):
    """Discover once per due day and prepare the oldest due month for review.

    The collection and preparation are separate transactions. A partial fetch
    leaves the already-observed evidence available for monthly analysis.
    """
    if collector is None or preparer is None:
        from .recheck import collect, prepare
        collector = collector or collect
        preparer = preparer or prepare
    actual = moscow(at)
    finished_at = (lambda: actual) if at is not None else moscow
    with connect() as db, process_lock(db) as locked:
        if not locked:
            return {"status": "running", "observed_at": _stamp(actual)}
        setup(db)
        daily = _collect_day(db, actual, collector, finished_at)
        # A long collection can cross the report deadline.
        monthly_result = _prepare(db, finished_at(), preparer, finished_at)
    return {"status":"checked","observed_at":_stamp(actual),"daily":daily,"monthly":monthly_result}


def schedule_status(at=None, db=None):
    actual = moscow(at)
    with (connect() if db is None else nullcontext(db)) as db:
        setup(db)
        slot = _daily_slot(actual)
        period = slot.date().isoformat()
        last = db.execute("SELECT * FROM worker_slots WHERE kind='daily' AND period=?", (period,)).fetchone()
        daily_next = slot
        if last:
            if last["state"] == "done":
                daily_next = slot+timedelta(days=1)
            elif last["retry_at"]:
                daily_next = min(datetime.fromisoformat(last["retry_at"]), slot+timedelta(days=1))
        month, due = _due_month(db, actual)
        prepared = db.execute("SELECT * FROM worker_slots WHERE kind='monthly' AND period=?", (month,)).fetchone()
        pending = db.execute("SELECT month FROM drafts WHERE area='live'").fetchone()
        return {
            "zone":ZONE.key, "daily_next":_stamp(max(daily_next, actual)),
            "daily_state":last["state"] if last else "due",
            "monthly_period":month, "monthly_due":_stamp(due),
            "monthly_state":prepared["state"] if prepared else ("due" if due<=actual else "early"),
            "draft":pending["month"] if pending else None,
        }


def monthly(at=None, collector=None):
    """The monthly CLI follows the worker. Keep the historical injected collector API."""
    if collector is None:
        result=tick(at=at)
        return result.get("monthly", {"status":result["status"]})
    return _legacy_monthly(at, collector)

def _legacy_monthly(at, collector):
    at=moscow(at)
    period=at.strftime("%Y-%m")
    due=at.replace(day=1,hour=9,minute=0,second=0,microsecond=0)
    if at<due:return {"status":"early"}
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        seen=db.execute("select state,changed from monthly_runs where month=?",(period,)).fetchone()
        if seen:
            state,stamp=seen
            age=at-datetime.fromisoformat(stamp)
            if state=="done" or (state=="running" and age<timedelta(minutes=30)) or (state=="failed" and age<timedelta(hours=12)):
                return {"status":state}
        db.execute("insert into monthly_runs(month,state,changed) values(?,?,?) on conflict(month) do update set state=excluded.state,changed=excluded.changed",(period,"running",at.isoformat()))
    try:
        results=collector(day=at.date())
        success=all(v["ok"] for v in results)
    except Exception as exc:
        results=[{"ok":False,"detail":str(exc)}]
        success=False
    state="done" if success else "failed"
    with connect() as db:
        db.execute("update monthly_runs set state=?, changed=? where month=?",(state,at.isoformat(),period))
    return {"status":state,"sources":results}


def monitor():
    """Optional in-process runner for older callers. launchd uses one-shot tick()."""
    stop=Event()
    while True:
        try:tick()
        except Exception as exc:print("Фоновый сбор:",exc,flush=True)
        stop.wait(600)
