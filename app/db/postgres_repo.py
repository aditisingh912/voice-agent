"""PostgreSQL repository implementation using psycopg3."""

from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, Iterator

from app.config import PROJECT_ROOT
from app.models.schemas import VALID_SLOTS
from data.mock_seed import BOOKED_CUSTOMERS_AND_VISITS, TECHNICIANS, WAITING_LIST

try:
    import psycopg
    from psycopg.rows import dict_row

    PSYCOPG_AVAILABLE = True
except ImportError:
    PSYCOPG_AVAILABLE = False


class PostgresRepo:
    """PostgreSQL implementation enforcing strict technician slot uniqueness."""

    def __init__(self, dsn: str) -> None:
        if not PSYCOPG_AVAILABLE:
            raise RuntimeError("psycopg package is not installed. Run `pip install psycopg[binary]`.")
        self.dsn = dsn

    @contextmanager
    def _conn(self) -> Iterator[Any]:
        conn = psycopg.connect(self.dsn, row_factory=dict_row)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_and_seed(self, visit_date: str) -> None:
        schema_sql = (PROJECT_ROOT / "db" / "postgres_schema.sql").read_text(encoding="utf-8")
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(schema_sql)
                cur.execute(
                    "TRUNCATE final_schedule, call_responses, waiting_list, visits, technicians, customers RESTART IDENTITY CASCADE;"
                )

                for tech in TECHNICIANS:
                    cur.execute(
                        """
                        INSERT INTO technicians (technician_id, name, phone, specialties_json, is_active)
                        VALUES (%s, %s, %s, %s, TRUE)
                        """,
                        (tech["id"], tech["name"], tech["phone"], json.dumps(tech["specialties"])),
                    )

                for item in BOOKED_CUSTOMERS_AND_VISITS:
                    cur.execute(
                        """
                        INSERT INTO customers (customer_id, name, phone, preferred_language, address, landmark, do_not_call)
                        VALUES (%s, %s, %s, %s, %s, %s, FALSE)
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
                    cur.execute(
                        """
                        INSERT INTO visits (
                            visit_id, customer_id, technician_id, visit_date, slot_code,
                            appliance_type, reported_issue, landmark, status, is_urgent
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'booked', FALSE)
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
                    cur.execute(
                        """
                        INSERT INTO final_schedule (
                            visit_id, technician_id, customer_id, visit_date, slot_code,
                            source_type, status, decision_reason
                        )
                        VALUES (%s, %s, %s, %s, %s, 'tentative_booked', 'tentative_booked', %s)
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
                    cur.execute(
                        """
                        INSERT INTO customers (customer_id, name, phone, preferred_language, address, landmark, do_not_call)
                        VALUES (%s, %s, %s, %s, %s, %s, FALSE)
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
                    cur.execute(
                        """
                        INSERT INTO waiting_list (
                            waitlist_id, customer_id, appliance_type, reported_issue,
                            preferred_slot, priority, status
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, 'waiting')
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
            with conn.cursor() as cur:
                cur.execute(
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
                        v.visit_date::text AS visit_date,
                        v.slot_code,
                        v.appliance_type,
                        v.reported_issue,
                        v.status
                    FROM visits v
                    JOIN customers c ON c.customer_id = v.customer_id
                    WHERE v.visit_id = %s
                    """,
                    (visit_id,),
                )
                row = cur.fetchone()
                if not row:
                    raise KeyError(f"Visit {visit_id} not found")
                return dict(row)

    def list_initial_visits(self, visit_date: str) -> list[dict[str, Any]]:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT v.visit_id, v.customer_id, c.name AS customer_name, c.phone,
                           v.technician_id, v.slot_code, v.appliance_type, v.status
                    FROM visits v
                    JOIN customers c ON c.customer_id = v.customer_id
                    WHERE v.visit_date = %s AND v.visit_id LIKE 'V0%' OR (v.visit_date = %s AND v.visit_id = 'V10')
                    ORDER BY v.visit_id ASC
                    """,
                    (visit_date, visit_date),
                )
                return [dict(r) for r in cur.fetchall()]

    def list_technicians(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT technician_id, name, phone, specialties_json FROM technicians WHERE is_active = TRUE ORDER BY technician_id ASC")
                rows = []
                for r in cur.fetchall():
                    d = dict(r)
                    d["specialties"] = json.loads(d.pop("specialties_json"))
                    rows.append(d)
                return rows

    def get_available_technicians_for_slot(
        self, visit_date: str, slot_code: str, appliance_type: str | None = None
    ) -> list[dict[str, Any]]:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT t.technician_id, t.name, t.specialties_json
                    FROM technicians t
                    WHERE t.is_active = TRUE
                      AND NOT EXISTS (
                          SELECT 1 FROM final_schedule fs
                          WHERE fs.technician_id = t.technician_id
                            AND fs.visit_date = %s
                            AND fs.slot_code = %s
                      )
                    ORDER BY t.technician_id ASC
                    """,
                    (visit_date, slot_code),
                )
                candidates = []
                for r in cur.fetchall():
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
            techs = self.get_available_technicians_for_slot(visit_date, slot, appliance_type)
            for t in techs:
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
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO call_responses (
                        visit_id, customer_id, attempt_number, call_status, dtmf_key, raw_response_summary
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    """,
                    (visit_id, customer_id, attempt_number, call_status, dtmf_key, summary),
                )

    def mark_customer_dnd(self, customer_id: str) -> None:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE customers SET do_not_call = TRUE WHERE customer_id = %s",
                    (customer_id,),
                )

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
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE visits
                    SET status = %s,
                        reported_issue = COALESCE(%s, reported_issue),
                        landmark = COALESCE(%s, landmark),
                        is_urgent = %s,
                        notes = COALESCE(%s, notes),
                        updated_at = NOW()
                    WHERE visit_id = %s
                    """,
                    (status, reported_issue, landmark, is_urgent, notes, visit_id),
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
            with conn.cursor() as cur:
                # Remove old tentative assignment for this visit if moving slots, then insert atomically
                cur.execute("DELETE FROM final_schedule WHERE visit_id = %s", (visit_id,))
                cur.execute(
                    """
                    INSERT INTO final_schedule (
                        visit_id, technician_id, customer_id, visit_date, slot_code,
                        source_type, status, decision_reason
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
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
                cur.execute(
                    "UPDATE visits SET technician_id = %s, slot_code = %s, updated_at = NOW() WHERE visit_id = %s",
                    (technician_id, slot_code, visit_id),
                )

    def release_schedule_slot(self, visit_id: str) -> tuple[str | None, str | None]:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM final_schedule WHERE visit_id = %s RETURNING technician_id, slot_code",
                    (visit_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None, None
                return row["technician_id"], row["slot_code"]

    def assign_waitlist_to_freed_slots(self, visit_date: str) -> list[dict[str, Any]]:
        assigned: list[dict[str, Any]] = []
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT w.waitlist_id, w.customer_id, c.name AS customer_name, c.landmark,
                           w.appliance_type, w.reported_issue, w.preferred_slot, w.priority
                    FROM waiting_list w
                    JOIN customers c ON c.customer_id = w.customer_id
                    WHERE w.status = 'waiting' AND c.do_not_call = FALSE
                    ORDER BY w.priority ASC
                    FOR UPDATE
                    """
                )
                waiters = [dict(r) for r in cur.fetchall()]
                if not waiters:
                    return []

                cur.execute("SELECT COUNT(*) AS cnt FROM visits")
                next_num = int(cur.fetchone()["cnt"]) + 1

                # Pass 1: Preferred slot exact matches first
                remaining: list[dict[str, Any]] = []
                for wl in waiters:
                    match = self._pick_slot_in_tx(cur, visit_date, wl["preferred_slot"], wl["appliance_type"], exact_only=True)
                    if match:
                        entry = self._commit_waitlist_assignment(cur, wl, match, visit_date, f"V{next_num:02d}")
                        next_num += 1
                        assigned.append(entry)
                    else:
                        remaining.append(wl)

                # Pass 2: Any open slot fallback for remaining waitlist customers
                for wl in remaining:
                    match = self._pick_slot_in_tx(cur, visit_date, wl["preferred_slot"], wl["appliance_type"], exact_only=False)
                    if match:
                        entry = self._commit_waitlist_assignment(cur, wl, match, visit_date, f"V{next_num:02d}")
                        next_num += 1
                        assigned.append(entry)

        return assigned

    def _pick_slot_in_tx(
        self, cur: Any, visit_date: str, preferred_slot: str, appliance_type: str, exact_only: bool
    ) -> dict[str, Any] | None:
        slots_to_check = [preferred_slot] if exact_only else [preferred_slot] + [s for s in VALID_SLOTS if s != preferred_slot]
        for slot in slots_to_check:
            cur.execute(
                """
                SELECT t.technician_id, t.name, t.specialties_json
                FROM technicians t
                WHERE t.is_active = TRUE
                  AND NOT EXISTS (
                      SELECT 1 FROM final_schedule fs
                      WHERE fs.technician_id = t.technician_id
                        AND fs.visit_date = %s
                        AND fs.slot_code = %s
                  )
                ORDER BY t.technician_id ASC
                """,
                (visit_date, slot),
            )
            rows = cur.fetchall()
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
        self, cur: Any, wl: dict[str, Any], match: dict[str, Any], visit_date: str, new_visit_id: str
    ) -> dict[str, Any]:
        reason = (
            f"Waitlist {wl['waitlist_id']} ({wl['customer_name']}) assigned to freed/open slot "
            f"{match['slot_code']} with {match['technician_name']} matching {wl['appliance_type']}."
        )
        cur.execute(
            """
            INSERT INTO visits (
                visit_id, customer_id, technician_id, visit_date, slot_code,
                appliance_type, reported_issue, landmark, status, is_urgent, notes
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'confirmed', FALSE, %s)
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
        cur.execute(
            """
            INSERT INTO final_schedule (
                visit_id, technician_id, customer_id, visit_date, slot_code,
                source_type, status, decision_reason
            )
            VALUES (%s, %s, %s, %s, %s, 'waitlist', 'waitlist_assigned', %s)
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
        cur.execute(
            "UPDATE waiting_list SET status = 'assigned', assigned_visit_id = %s WHERE waitlist_id = %s",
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
            with conn.cursor() as cur:
                cur.execute(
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
                    WHERE fs.visit_date = %s
                    ORDER BY t.technician_id ASC, fs.slot_code ASC
                    """,
                    (visit_date,),
                )
                return [dict(r) for r in cur.fetchall()]

    def get_call_responses(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT cr.response_id, cr.visit_id, cr.customer_id, c.name AS customer_name,
                           cr.attempt_number, cr.call_status, cr.dtmf_key, cr.raw_response_summary,
                           c.do_not_call, cr.created_at::text AS created_at
                    FROM call_responses cr
                    JOIN customers c ON c.customer_id = cr.customer_id
                    ORDER BY cr.response_id ASC
                    """
                )
                return [dict(r) for r in cur.fetchall()]

    def get_waiting_list(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT w.waitlist_id, w.customer_id, c.name AS customer_name, w.appliance_type,
                           w.preferred_slot, w.priority, w.status, w.assigned_visit_id
                    FROM waiting_list w
                    JOIN customers c ON c.customer_id = w.customer_id
                    ORDER BY w.priority ASC
                    """
                )
                return [dict(r) for r in cur.fetchall()]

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
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO final_schedule (
                            visit_id, technician_id, customer_id, visit_date, slot_code,
                            source_type, status, decision_reason
                        )
                        VALUES (%s, %s, %s, %s, %s, 'waitlist', 'waitlist_assigned', 'Double-booking test')
                        """,
                        (visit_id, technician_id, customer_id, visit_date, slot_code),
                    )
            return True
        except Exception:
            return False
