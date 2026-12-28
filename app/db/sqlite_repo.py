"""SQLite relational repository mirroring the exact PostgreSQL schema & constraints for offline verification."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.models.schemas import VALID_SLOTS
from data.mock_seed import BOOKED_CUSTOMERS_AND_VISITS, TECHNICIANS, WAITING_LIST

SQLITE_SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

DROP TABLE IF EXISTS final_schedule;
DROP TABLE IF EXISTS call_responses;
DROP TABLE IF EXISTS waiting_list;
DROP TABLE IF EXISTS visits;
DROP TABLE IF EXISTS technicians;
DROP TABLE IF EXISTS customers;

CREATE TABLE customers (
    customer_id         TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    phone               TEXT NOT NULL UNIQUE,
    preferred_language  TEXT NOT NULL DEFAULT 'en',
    address             TEXT NOT NULL,
    landmark            TEXT NOT NULL,
    do_not_call         INTEGER NOT NULL DEFAULT 0,
    created_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE technicians (
    technician_id       TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    phone               TEXT NOT NULL UNIQUE,
    specialties_json    TEXT NOT NULL,
    is_active           INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE visits (
    visit_id            TEXT PRIMARY KEY,
    customer_id         TEXT NOT NULL REFERENCES customers(customer_id),
    technician_id       TEXT REFERENCES technicians(technician_id),
    visit_date          TEXT NOT NULL,
    slot_code           TEXT NOT NULL CHECK (
                            slot_code IN ('09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00')
                        ),
    appliance_type      TEXT NOT NULL,
    reported_issue      TEXT NOT NULL,
    landmark            TEXT,
    status              TEXT NOT NULL DEFAULT 'booked',
    is_urgent           INTEGER NOT NULL DEFAULT 0,
    notes               TEXT,
    created_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE waiting_list (
    waitlist_id         TEXT PRIMARY KEY,
    customer_id         TEXT NOT NULL REFERENCES customers(customer_id),
    appliance_type      TEXT NOT NULL,
    reported_issue      TEXT NOT NULL,
    preferred_slot      TEXT NOT NULL CHECK (
                            preferred_slot IN ('09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00')
                        ),
    priority            INTEGER NOT NULL,
    status              TEXT NOT NULL DEFAULT 'waiting',
    assigned_visit_id   TEXT REFERENCES visits(visit_id),
    created_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE call_responses (
    response_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    visit_id            TEXT NOT NULL REFERENCES visits(visit_id),
    customer_id         TEXT NOT NULL REFERENCES customers(customer_id),
    attempt_number      INTEGER NOT NULL DEFAULT 1,
    call_status         TEXT NOT NULL,
    dtmf_key            TEXT,
    raw_response_summary TEXT,
    created_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE final_schedule (
    schedule_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    visit_id            TEXT NOT NULL REFERENCES visits(visit_id),
    technician_id       TEXT NOT NULL REFERENCES technicians(technician_id),
    customer_id         TEXT NOT NULL REFERENCES customers(customer_id),
    visit_date          TEXT NOT NULL,
    slot_code           TEXT NOT NULL CHECK (
                            slot_code IN ('09:00-11:00', '11:00-13:00', '14:00-16:00', '16:00-18:00')
                        ),
    source_type         TEXT NOT NULL,
    status              TEXT NOT NULL,
    decision_reason     TEXT NOT NULL,
    created_at          TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (technician_id, visit_date, slot_code),
    UNIQUE (visit_id)
);
"""


class SqliteRepo:
    """SQLite mirror of PostgresRepo for zero-dependency execution and unit testing."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_and_seed(self, visit_date: str) -> None:
        with self._conn() as conn:
            conn.executescript(SQLITE_SCHEMA_SQL)
            for tech in TECHNICIANS:
                conn.execute(
                    "INSERT INTO technicians (technician_id, name, phone, specialties_json, is_active) VALUES (?, ?, ?, ?, 1)",
                    (tech["id"], tech["name"], tech["phone"], json.dumps(tech["specialties"])),
                )

            for item in BOOKED_CUSTOMERS_AND_VISITS:
                conn.execute(
                    """
                    INSERT INTO customers (customer_id, name, phone, preferred_language, address, landmark, do_not_call)
                    VALUES (?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        item["customer_id"],
                        item["customer_name"],
                        item["phone"],
                        item["preferred_language"],
                        item["address"],
                        item["landmark"],
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO visits (
                        visit_id, customer_id, technician_id, visit_date, slot_code,
                        appliance_type, reported_issue, landmark, status, is_urgent
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'booked', 0)
                    """,
                    (
                        item["visit_id"],
                        item["customer_id"],
                        item["technician_id"],
                        visit_date,
                        item["slot_code"],
                        item["appliance_type"],
                        item["reported_issue"],
                        item["landmark"],
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO final_schedule (
                        visit_id, technician_id, customer_id, visit_date, slot_code,
                        source_type, status, decision_reason
                    )
                    VALUES (?, ?, ?, ?, ?, 'tentative_booked', 'tentative_booked', ?)
                    """,
                    (
                        item["visit_id"],
                        item["technician_id"],
                        item["customer_id"],
                        visit_date,
                        item["slot_code"],
                        "Initial pre-call booking awaiting confirmation.",
                    ),
                )

            for wl in WAITING_LIST:
                conn.execute(
                    """
                    INSERT INTO customers (customer_id, name, phone, preferred_language, address, landmark, do_not_call)
                    VALUES (?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        wl["customer_id"],
                        wl["customer_name"],
                        wl["phone"],
                        wl["preferred_language"],
                        wl["address"],
                        wl["landmark"],
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO waiting_list (
                        waitlist_id, customer_id, appliance_type, reported_issue,
                        preferred_slot, priority, status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, 'waiting')
                    """,
                    (
                        wl["waitlist_id"],
                        wl["customer_id"],
                        wl["appliance_type"],
                        wl["reported_issue"],
                        wl["preferred_slot"],
                        wl["priority"],
                    ),
                )

    def get_visit_context(self, visit_id: str) -> dict[str, Any]:
        with self._conn() as conn:
            row = conn.execute(
                """
                SELECT
                    v.visit_id,
                    v.customer_id,
                    c.name AS customer_name,
                    c.phone AS customer_phone,
                    c.preferred_language,
                    c.address,
                    COALESCE(v.landmark, c.landmark) AS landmark,
                    c.do_not_call,
                    v.technician_id,
                    v.visit_date,
                    v.slot_code,
                    v.appliance_type,
                    v.reported_issue,
                    v.status
                FROM visits v
                JOIN customers c ON c.customer_id = v.customer_id
                WHERE v.visit_id = ?
                """,
                (visit_id,),
            ).fetchone()
            if not row:
                raise KeyError(f"Visit {visit_id} not found")
            d = dict(row)
            d["do_not_call"] = bool(d["do_not_call"])
            return d

    def list_initial_visits(self, visit_date: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT v.visit_id, v.customer_id, c.name AS customer_name, c.phone,
                       v.technician_id, v.slot_code, v.appliance_type, v.status
                FROM visits v
                JOIN customers c ON c.customer_id = v.customer_id
                WHERE v.visit_date = ? AND (v.visit_id LIKE 'V0%' OR v.visit_id = 'V10')
                ORDER BY v.visit_id ASC
                """,
                (visit_date,),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_technicians(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT technician_id, name, phone, specialties_json FROM technicians WHERE is_active = 1 ORDER BY technician_id ASC"
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["specialties"] = json.loads(d.pop("specialties_json"))
                result.append(d)
            return result

    def get_available_technicians_for_slot(
        self, visit_date: str, slot_code: str, appliance_type: str | None = None
    ) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT t.technician_id, t.name, t.specialties_json
                FROM technicians t
                WHERE t.is_active = 1
                  AND NOT EXISTS (
                      SELECT 1 FROM final_schedule fs
                      WHERE fs.technician_id = t.technician_id
                        AND fs.visit_date = ?
                        AND fs.slot_code = ?
                  )
                ORDER BY t.technician_id ASC
                """,
                (visit_date, slot_code),
            ).fetchall()
            candidates = []
            for r in rows:
                specs = json.loads(r["specialties_json"])
                candidates.append(
                    {
                        "technician_id": r["technician_id"],
                        "name": r["name"],
                        "specialties": specs,
                        "specialty_match": (appliance_type in specs) if appliance_type else True,
                    }
                )
            candidates.sort(key=lambda c: (not c["specialty_match"], c["technician_id"]))
            return candidates

    def list_open_slots(self, visit_date: str, appliance_type: str | None = None) -> list[dict[str, Any]]:
        open_slots: list[dict[str, Any]] = []
        for slot in VALID_SLOTS:
            for t in self.get_available_technicians_for_slot(visit_date, slot, appliance_type):
                open_slots.append({"slot_code": slot, **t})
        return open_slots

    def record_call_response(
        self,
        visit_id: str,
        customer_id: str,
        call_status: str,
        dtmf_key: str | None,
        summary: str,
        attempt_number: int = 1,
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO call_responses (
                    visit_id, customer_id, attempt_number, call_status, dtmf_key, raw_response_summary
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (visit_id, customer_id, attempt_number, call_status, dtmf_key, summary),
            )

    def mark_customer_dnd(self, customer_id: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE customers SET do_not_call = 1 WHERE customer_id = ?", (customer_id,))

    def update_visit_details(
        self,
        visit_id: str,
        status: str,
        reported_issue: str | None = None,
        landmark: str | None = None,
        is_urgent: bool = False,
        notes: str | None = None,
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                """
                UPDATE visits
                SET status = ?,
                    reported_issue = COALESCE(?, reported_issue),
                    landmark = COALESCE(?, landmark),
                    is_urgent = ?,
                    notes = COALESCE(?, notes),
                    updated_at = CURRENT_TIMESTAMP
                WHERE visit_id = ?
                """,
                (status, reported_issue, landmark, 1 if is_urgent else 0, notes, visit_id),
            )

    def confirm_or_hold_schedule(
        self,
        visit_id: str,
        technician_id: str,
        customer_id: str,
        visit_date: str,
        slot_code: str,
        source_type: str,
        status: str,
        decision_reason: str,
    ) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM final_schedule WHERE visit_id = ?", (visit_id,))
            conn.execute(
                """
                INSERT INTO final_schedule (
                    visit_id, technician_id, customer_id, visit_date, slot_code,
                    source_type, status, decision_reason
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    visit_id,
                    technician_id,
                    customer_id,
                    visit_date,
                    slot_code,
                    source_type,
                    status,
                    decision_reason,
                ),
            )
            conn.execute(
                "UPDATE visits SET technician_id = ?, slot_code = ?, updated_at = CURRENT_TIMESTAMP WHERE visit_id = ?",
                (technician_id, slot_code, visit_id),
            )

    def release_schedule_slot(self, visit_id: str) -> tuple[str | None, str | None]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT technician_id, slot_code FROM final_schedule WHERE visit_id = ?",
                (visit_id,),
            ).fetchone()
            if not row:
                return None, None
            conn.execute("DELETE FROM final_schedule WHERE visit_id = ?", (visit_id,))
            return row["technician_id"], row["slot_code"]

    def assign_waitlist_to_freed_slots(self, visit_date: str) -> list[dict[str, Any]]:
        assigned: list[dict[str, Any]] = []
        with self._conn() as conn:
            waiters = [
                dict(r)
                for r in conn.execute(
                    """
                    SELECT w.waitlist_id, w.customer_id, c.name AS customer_name, c.landmark,
                           w.appliance_type, w.reported_issue, w.preferred_slot, w.priority
                    FROM waiting_list w
                    JOIN customers c ON c.customer_id = w.customer_id
                    WHERE w.status = 'waiting' AND c.do_not_call = 0
                    ORDER BY w.priority ASC
                    """
                ).fetchall()
            ]
            if not waiters:
                return []

            next_num = int(conn.execute("SELECT COUNT(*) AS cnt FROM visits").fetchone()["cnt"]) + 1

            remaining: list[dict[str, Any]] = []
            for wl in waiters:
                match = self._pick_slot_in_tx(conn, visit_date, wl["preferred_slot"], wl["appliance_type"], exact_only=True)
                if match:
                    entry = self._commit_waitlist_assignment(conn, wl, match, visit_date, f"V{next_num:02d}")
                    next_num += 1
                    assigned.append(entry)
                else:
                    remaining.append(wl)

            for wl in remaining:
                match = self._pick_slot_in_tx(conn, visit_date, wl["preferred_slot"], wl["appliance_type"], exact_only=False)
                if match:
                    entry = self._commit_waitlist_assignment(conn, wl, match, visit_date, f"V{next_num:02d}")
                    next_num += 1
                    assigned.append(entry)

        return assigned

    def _pick_slot_in_tx(
        self, conn: sqlite3.Connection, visit_date: str, preferred_slot: str, appliance_type: str, exact_only: bool
    ) -> dict[str, Any] | None:
        slots = [preferred_slot] if exact_only else [preferred_slot] + [s for s in VALID_SLOTS if s != preferred_slot]
        for slot in slots:
            rows = conn.execute(
                """
                SELECT t.technician_id, t.name, t.specialties_json
                FROM technicians t
                WHERE t.is_active = 1
                  AND NOT EXISTS (
                      SELECT 1 FROM final_schedule fs
                      WHERE fs.technician_id = t.technician_id
                        AND fs.visit_date = ?
                        AND fs.slot_code = ?
                  )
                ORDER BY t.technician_id ASC
                """,
                (visit_date, slot),
            ).fetchall()
            if not rows:
                continue
            scored = []
            for r in rows:
                specs = json.loads(r["specialties_json"])
                scored.append((0 if appliance_type in specs else 1, r["technician_id"], r["name"]))
            scored.sort()
            _, tech_id, tech_name = scored[0]
            return {"slot_code": slot, "technician_id": tech_id, "technician_name": tech_name}
        return None

    def _commit_waitlist_assignment(
        self, conn: sqlite3.Connection, wl: dict[str, Any], match: dict[str, Any], visit_date: str, new_visit_id: str
    ) -> dict[str, Any]:
        reason = (
            f"Waitlist {wl['waitlist_id']} ({wl['customer_name']}) assigned to freed/open slot "
            f"{match['slot_code']} with {match['technician_name']} matching {wl['appliance_type']}."
        )
        conn.execute(
            """
            INSERT INTO visits (
                visit_id, customer_id, technician_id, visit_date, slot_code,
                appliance_type, reported_issue, landmark, status, is_urgent, notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'confirmed', 0, ?)
            """,
            (
                new_visit_id,
                wl["customer_id"],
                match["technician_id"],
                visit_date,
                match["slot_code"],
                wl["appliance_type"],
                wl["reported_issue"],
                wl["landmark"],
                reason,
            ),
        )
        conn.execute(
            """
            INSERT INTO final_schedule (
                visit_id, technician_id, customer_id, visit_date, slot_code,
                source_type, status, decision_reason
            )
            VALUES (?, ?, ?, ?, ?, 'waitlist', 'waitlist_assigned', ?)
            """,
            (
                new_visit_id,
                match["technician_id"],
                wl["customer_id"],
                visit_date,
                match["slot_code"],
                reason,
            ),
        )
        conn.execute(
            "UPDATE waiting_list SET status = 'assigned', assigned_visit_id = ? WHERE waitlist_id = ?",
            (new_visit_id, wl["waitlist_id"]),
        )
        return {
            "waitlist_id": wl["waitlist_id"],
            "new_visit_id": new_visit_id,
            "customer_id": wl["customer_id"],
            "customer_name": wl["customer_name"],
            "technician_id": match["technician_id"],
            "technician_name": match["technician_name"],
            "slot_code": match["slot_code"],
            "one_line_reason": reason,
        }

    def get_tomorrow_schedule_by_technician(self, visit_date: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT
                    t.technician_id,
                    t.name AS technician_name,
                    fs.slot_code,
                    fs.visit_id,
                    c.name AS customer_name,
                    c.phone,
                    v.appliance_type,
                    v.reported_issue,
                    COALESCE(v.landmark, c.landmark) AS landmark,
                    fs.source_type,
                    fs.status,
                    fs.decision_reason
                FROM final_schedule fs
                JOIN technicians t ON t.technician_id = fs.technician_id
                JOIN customers c ON c.customer_id = fs.customer_id
                JOIN visits v ON v.visit_id = fs.visit_id
                WHERE fs.visit_date = ?
                ORDER BY t.technician_id ASC, fs.slot_code ASC
                """,
                (visit_date,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_call_responses(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT cr.response_id, cr.visit_id, cr.customer_id, c.name AS customer_name,
                       cr.attempt_number, cr.call_status, cr.dtmf_key, cr.raw_response_summary,
                       c.do_not_call, cr.created_at
                FROM call_responses cr
                JOIN customers c ON c.customer_id = cr.customer_id
                ORDER BY cr.response_id ASC
                """
            ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["do_not_call"] = bool(d["do_not_call"])
                result.append(d)
            return result

    def get_waiting_list(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT w.waitlist_id, w.customer_id, c.name AS customer_name, w.appliance_type,
                       w.preferred_slot, w.priority, w.status, w.assigned_visit_id
                FROM waiting_list w
                JOIN customers c ON c.customer_id = w.customer_id
                ORDER BY w.priority ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def attempt_raw_schedule_insert(
        self,
        visit_id: str,
        technician_id: str,
        customer_id: str,
        visit_date: str,
        slot_code: str,
    ) -> bool:
        try:
            with self._conn() as conn:
                conn.execute(
                    """
                    INSERT INTO final_schedule (
                        visit_id, technician_id, customer_id, visit_date, slot_code,
                        source_type, status, decision_reason
                    )
                    VALUES (?, ?, ?, ?, ?, 'waitlist', 'waitlist_assigned', 'Double-booking test')
                    """,
                    (visit_id, technician_id, customer_id, visit_date, slot_code),
                )
            return True
        except sqlite3.IntegrityError:
            return False
