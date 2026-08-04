"""
Placement Prep Tracker — MCP Server

Tracks:
1. companies      -> job desc, test date/time, round type, status per company
2. study_topics   -> what you're studying, status, optionally linked to a company

Run locally (stdio, for Claude Desktop):
    python main.py

Run locally (HTTP, for testing before deploy):
    fastmcp run main.py:mcp --transport streamable-http --port 8000

Deploy: push this repo to GitHub, connect it in fastmcp.cloud,
set entrypoint to "main.py:mcp".
"""

import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Optional

from fastmcp import FastMCP

# DB path is env-configurable so you can swap to a persistent volume/path
# without touching code. Defaults to a local file for dev.
DB_PATH = os.environ.get("DB_PATH", "placement.db")

mcp = FastMCP("Placement Prep Tracker")


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS companies (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_name TEXT NOT NULL,
                role TEXT,
                job_description TEXT,
                test_date TEXT,                    -- YYYY-MM-DD
                test_time TEXT,                     -- e.g. "10:00 AM" or "14:30"
                round_type TEXT,                    -- OA / Technical / HR / GD / etc.
                status TEXT DEFAULT 'upcoming',      -- upcoming/cleared/rejected/withdrawn
                notes TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now'))
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS study_topics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topic TEXT NOT NULL,
                category TEXT DEFAULT 'Other',       -- DSA / System Design / OS / DBMS / OOP / ML / Other
                status TEXT DEFAULT 'not_started',    -- not_started/in_progress/completed/needs_revision
                company_id INTEGER,                   -- optional link -> companies.id
                notes TEXT DEFAULT '',
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now')),
                FOREIGN KEY (company_id) REFERENCES companies (id)
            )
            """
        )
        conn.commit()


# ---------------------------------------------------------------------------
# COMPANY TOOLS
# ---------------------------------------------------------------------------

@mcp.tool()
def add_company(
    company_name: str,
    test_date: str,
    test_time: str = "",
    role: str = "",
    job_description: str = "",
    round_type: str = "",
    notes: str = "",
) -> dict:
    """
    Add a new company/placement drive entry with its test date and timing.

    Args:
        company_name: Name of the company (e.g. "Demandbase")
        test_date: Date of the test/round in YYYY-MM-DD format
        test_time: Time of the test (e.g. "10:00 AM" or "14:30")
        role: Job role/position (e.g. "SDE Intern", "ML Engineer")
        job_description: Full or summarized JD text
        round_type: OA / Technical Interview / HR / Group Discussion / etc.
        notes: Any additional notes
    """
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO companies
               (company_name, role, job_description, test_date, test_time, round_type, notes)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (company_name, role, job_description, test_date, test_time, round_type, notes),
        )
        conn.commit()
        return {
            "id": cur.lastrowid,
            "message": f"Added {company_name} — {round_type or 'round'} on {test_date} {test_time}".strip(),
        }


@mcp.tool()
def list_companies(status: str = "", upcoming_only: bool = False) -> list[dict]:
    """
    List tracked companies/placement drives, sorted by test date.

    Args:
        status: Filter by status: upcoming / cleared / rejected / withdrawn. Empty = all.
        upcoming_only: If true, only show entries with test_date today or later.
    """
    query = "SELECT * FROM companies WHERE 1=1"
    params: list = []
    if status:
        query += " AND status = ?"
        params.append(status)
    if upcoming_only:
        query += " AND test_date >= ?"
        params.append(date.today().isoformat())
    query += " ORDER BY test_date ASC"
    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


@mcp.tool()
def get_upcoming_tests(days_ahead: int = 7) -> list[dict]:
    """
    Get tests/rounds scheduled within the next N days (status='upcoming' only).

    Args:
        days_ahead: How many days from today to look ahead. Default 7.
    """
    today = date.today()
    end = today + timedelta(days=days_ahead)
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT * FROM companies
               WHERE test_date BETWEEN ? AND ? AND status = 'upcoming'
               ORDER BY test_date ASC, test_time ASC""",
            (today.isoformat(), end.isoformat()),
        ).fetchall()
        return [dict(r) for r in rows]


@mcp.tool()
def get_company_details(company_id: int) -> dict:
    """
    Get full details for one company, including any study topics linked to it.

    Args:
        company_id: The company's ID (from list_companies)
    """
    with get_conn() as conn:
        company = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
        if not company:
            return {"error": f"No company with id {company_id}"}
        topics = conn.execute(
            "SELECT * FROM study_topics WHERE company_id = ? ORDER BY created_at DESC",
            (company_id,),
        ).fetchall()
        result = dict(company)
        result["study_topics"] = [dict(t) for t in topics]
        return result


@mcp.tool()
def update_company_status(company_id: int, status: str, notes: str = "") -> dict:
    """
    Update a company's status after a round result, optionally appending a note.

    Args:
        company_id: The company's ID (from list_companies)
        status: New status: upcoming / cleared / rejected / withdrawn
        notes: Optional note to append, e.g. "Cleared OA, interview on 12 Aug"
    """
    with get_conn() as conn:
        conn.execute("UPDATE companies SET status = ? WHERE id = ?", (status, company_id))
        if notes:
            stamped = f"\n[{datetime.now().strftime('%Y-%m-%d %H:%M')}] {notes}"
            conn.execute("UPDATE companies SET notes = notes || ? WHERE id = ?", (stamped, company_id))
        conn.commit()
        row = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
        return dict(row) if row else {"error": "not found"}


@mcp.tool()
def delete_company(company_id: int) -> dict:
    """
    Delete a company entry and any study topics linked to it.

    Args:
        company_id: The company's ID (from list_companies)
    """
    with get_conn() as conn:
        conn.execute("DELETE FROM study_topics WHERE company_id = ?", (company_id,))
        conn.execute("DELETE FROM companies WHERE id = ?", (company_id,))
        conn.commit()
        return {"message": f"Deleted company {company_id} and its linked topics"}


# ---------------------------------------------------------------------------
# STUDY TOPIC TOOLS
# ---------------------------------------------------------------------------

@mcp.tool()
def add_study_topic(
    topic: str,
    category: str = "Other",
    status: str = "not_started",
    company_id: Optional[int] = None,
    notes: str = "",
) -> dict:
    """
    Add a topic you're studying/preparing for placements.

    Args:
        topic: What you're studying, e.g. "Graph algorithms - Dijkstra"
        category: DSA / System Design / OS / DBMS / OOP / ML / Other
        status: not_started / in_progress / completed / needs_revision
        company_id: Optional — link this to a specific company's prep (id from list_companies)
        notes: Notes, resources, or progress details
    """
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO study_topics (topic, category, status, company_id, notes)
               VALUES (?, ?, ?, ?, ?)""",
            (topic, category, status, company_id, notes),
        )
        conn.commit()
        return {"id": cur.lastrowid, "message": f"Added topic: {topic}"}


@mcp.tool()
def list_study_topics(
    category: str = "", status: str = "", company_id: Optional[int] = None
) -> list[dict]:
    """
    List study/prep topics with optional filters.

    Args:
        category: Filter by category (DSA, System Design, OS, DBMS, etc). Empty = all.
        status: Filter by status (not_started/in_progress/completed/needs_revision). Empty = all.
        company_id: Filter to topics linked to a specific company
    """
    query = "SELECT * FROM study_topics WHERE 1=1"
    params: list = []
    if category:
        query += " AND category = ?"
        params.append(category)
    if status:
        query += " AND status = ?"
        params.append(status)
    if company_id is not None:
        query += " AND company_id = ?"
        params.append(company_id)
    query += " ORDER BY updated_at DESC"
    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]


@mcp.tool()
def update_study_topic(topic_id: int, status: str = "", notes: str = "") -> dict:
    """
    Update a study topic's status and/or append a note.

    Args:
        topic_id: The topic's ID (from list_study_topics)
        status: New status: not_started / in_progress / completed / needs_revision
        notes: Note to append (progress update, resource link, etc.)
    """
    with get_conn() as conn:
        if status:
            conn.execute(
                "UPDATE study_topics SET status = ?, updated_at = datetime('now') WHERE id = ?",
                (status, topic_id),
            )
        if notes:
            stamped = f"\n[{datetime.now().strftime('%Y-%m-%d %H:%M')}] {notes}"
            conn.execute(
                "UPDATE study_topics SET notes = notes || ?, updated_at = datetime('now') WHERE id = ?",
                (stamped, topic_id),
            )
        conn.commit()
        row = conn.execute("SELECT * FROM study_topics WHERE id = ?", (topic_id,)).fetchone()
        return dict(row) if row else {"error": "not found"}


@mcp.tool()
def delete_study_topic(topic_id: int) -> dict:
    """
    Delete a study topic.

    Args:
        topic_id: The topic's ID (from list_study_topics)
    """
    with get_conn() as conn:
        conn.execute("DELETE FROM study_topics WHERE id = ?", (topic_id,))
        conn.commit()
        return {"message": f"Deleted topic {topic_id}"}


# ---------------------------------------------------------------------------
# DASHBOARD
# ---------------------------------------------------------------------------

@mcp.tool()
def get_prep_summary() -> dict:
    """
    Get an overall snapshot: upcoming tests, company status counts, study topic status counts.
    Good for a quick "where do I stand" check.
    """
    with get_conn() as conn:
        upcoming = conn.execute(
            """SELECT company_name, test_date, test_time, round_type FROM companies
               WHERE status = 'upcoming' AND test_date >= ?
               ORDER BY test_date ASC""",
            (date.today().isoformat(),),
        ).fetchall()
        company_counts = conn.execute(
            "SELECT status, COUNT(*) as count FROM companies GROUP BY status"
        ).fetchall()
        topic_counts = conn.execute(
            "SELECT status, COUNT(*) as count FROM study_topics GROUP BY status"
        ).fetchall()
        return {
            "upcoming_tests": [dict(r) for r in upcoming],
            "companies_by_status": {r["status"]: r["count"] for r in company_counts},
            "topics_by_status": {r["status"]: r["count"] for r in topic_counts},
        }


# ---------------------------------------------------------------------------

init_db()

if __name__ == "__main__":
    mcp.run()