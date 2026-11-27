"""SQLite persistence layer for the ClimbX League bot."""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

from common import (
    DEFAULT_DUO_WEEKLY_BONUS_POINTS,
    DEFAULT_HOLIDAY_CLIMB_POINTS,
    DEFAULT_ROUTE_ACTIVE_DAYS,
    DEFAULT_STREAK_BASE_POINTS,
    FOUR_DAY_PERIOD_SECONDS,
    MAX_ROUTE_ACTIVE_DAYS,
    WEEK_PERIOD_SECONDS,
    _compute_competition_ranks,
    _sanitize_single_line,
    normalize_route_category,
)

LOGGER = logging.getLogger(__name__)

_UNSET = object()


def _utc_now_str() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _utc_after_days_str(days: int) -> str:
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=days)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )

_STUDENT_COLS = (
    "telegram_id, full_name, username, COALESCE(username, full_name) AS display_name, "
    "email, registered_at, level, arkose_link, "
    "COALESCE(pub_full_name, 1) AS pub_full_name, "
    "COALESCE(pub_email, 0) AS pub_email, "
    "COALESCE(pub_level, 1) AS pub_level, "
    "COALESCE(pub_arkose, 1) AS pub_arkose, "
    "COALESCE(pub_history, 1) AS pub_history"
)
_REG_REQUEST_SELECT = """
    SELECT rr.id, rr.telegram_id,
           st.full_name AS old_full_name,
           st.username AS old_username,
           st.email AS old_email,
           rr.full_name, rr.username, rr.email,
           rr.status, rr.rejection_reason, rr.requested_at,
           rr.reviewed_at, rr.reviewer_id
    FROM registration_requests rr
    JOIN students st ON st.telegram_id = rr.telegram_id
"""
_ROUTE_SELECT = """
    SELECT r.id, r.name, r.points, r.active, r.category, r.zone_points,
           r.created_by_id, r.created_by_name, r.created_at, r.expires_at,
           COUNT(rp.id) AS photo_count
    FROM routes r
    LEFT JOIN route_photos rp ON rp.route_id = r.id
"""
_CHALLENGE_SELECT = """
    SELECT c.id, c.name, c.description, c.points, c.active, c.created_at,
           COUNT(cp.id) AS photo_count
    FROM challenges c
    LEFT JOIN challenge_photos cp ON cp.challenge_id = c.id
"""
_SUBMISSION_SELECT = """
    SELECT s.id, s.telegram_id, st.full_name,
           COALESCE(st.username, st.full_name) AS username,
           st.email, s.route_id,
           r.name AS route_name, r.name, r.points, r.zone_points,
           s.video_file_id, s.media_type,
           s.status, COALESCE(s.is_zone, 0) AS is_zone,
           s.awarded_points, s.rejection_reason,
           s.submitted_at, s.reviewed_at, s.reviewer_id
    FROM submissions s
    JOIN students st ON st.telegram_id = s.telegram_id
    JOIN routes r ON r.id = s.route_id
"""
_CHALLENGE_SUBMISSION_SELECT = """
    SELECT cs.id, cs.telegram_id, st.full_name,
           COALESCE(st.username, st.full_name) AS username,
           st.email, cs.challenge_id,
           c.name AS challenge_name, c.name, c.description, c.points,
           cs.video_file_id, cs.media_type,
           cs.status, cs.rejection_reason,
           cs.submitted_at, cs.reviewed_at, cs.reviewer_id
    FROM challenge_submissions cs
    JOIN students st ON st.telegram_id = cs.telegram_id
    JOIN challenges c ON c.id = cs.challenge_id
"""
_HOLIDAY_SUBMISSION_SELECT = """
    SELECT hs.id, hs.telegram_id, st.full_name,
           COALESCE(st.username, st.full_name) AS username,
           st.email, hs.file_id, hs.media_type,
           hs.status, hs.awarded_points, hs.rejection_reason,
           hs.submitted_at, hs.reviewed_at, hs.reviewer_id
    FROM holiday_submissions hs
    JOIN students st ON st.telegram_id = hs.telegram_id
"""


@dataclass(frozen=True)
class Duo:
    id: int
    name: str
    creator_id: int
    created_at: str
    member_ids: tuple[int, ...] = ()
    member_names: tuple[str, ...] = ()

    @property
    def member_count(self) -> int:
        return len(self.member_ids)

    @property
    def is_full(self) -> bool:
        return len(self.member_ids) >= 2


@dataclass(frozen=True)
class Route:
    id: int
    name: str
    points: int
    active: bool
    category: Optional[str] = None
    photo_count: int = 0
    zone_points: Optional[int] = None
    created_by_id: Optional[int] = None
    created_by_name: Optional[str] = None
    created_at: Optional[str] = None
    expires_at: Optional[str] = None


@dataclass(frozen=True)
class Challenge:
    id: int
    name: str
    points: int
    active: bool
    description: Optional[str] = None
    photo_count: int = 0


def _row_to_route(row: sqlite3.Row) -> Route:
    return Route(
        id=int(row["id"]),
        name=str(row["name"]),
        points=int(row["points"]),
        active=bool(row["active"]),
        category=str(row["category"]) if row["category"] is not None else None,
        photo_count=int(row["photo_count"]),
        zone_points=int(row["zone_points"]) if row["zone_points"] is not None else None,
        created_by_id=int(row["created_by_id"]) if row["created_by_id"] is not None else None,
        created_by_name=str(row["created_by_name"]) if row["created_by_name"] is not None else None,
        created_at=str(row["created_at"]) if row["created_at"] is not None else None,
        expires_at=str(row["expires_at"]) if row["expires_at"] is not None else None,
    )


def _row_to_challenge(row: sqlite3.Row) -> Challenge:
    return Challenge(
        id=int(row["id"]),
        name=str(row["name"]),
        points=int(row["points"]),
        active=bool(row["active"]),
        description=str(row["description"]) if row["description"] is not None else None,
        photo_count=int(row["photo_count"]),
    )


def _clean_optional_username(username: Optional[str]) -> Optional[str]:
    if username is None:
        return None
    cleaned = _sanitize_single_line(username.strip().lstrip("@"))
    return cleaned if cleaned else None


class LeagueStore:
    """SQLite repository containing the competition state."""

    def __init__(self, path: str | Path = "climbx_league.sqlite3") -> None:
        self.path = str(path)
        self._connection = sqlite3.connect(self.path, timeout=30.0)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA journal_mode = WAL")
        self._create_schema()

    def close(self) -> None:
        self._connection.close()

    def _table_columns(self, table: str) -> set[str]:
        return {
            row["name"]
            for row in self._connection.execute(f"PRAGMA table_info({table})").fetchall()
        }

    def _create_schema(self) -> None:
        self._connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS students (
                telegram_id INTEGER PRIMARY KEY,
                full_name TEXT NOT NULL,
                username TEXT,
                email TEXT NOT NULL,
                registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS registration_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL REFERENCES students(telegram_id),
                full_name TEXT NOT NULL,
                username TEXT,
                email TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'approved', 'rejected')),
                rejection_reason TEXT,
                requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                reviewed_at TEXT,
                reviewer_id INTEGER
            );
            CREATE TABLE IF NOT EXISTS admin_reg_request_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                request_id INTEGER NOT NULL REFERENCES registration_requests(id) ON DELETE CASCADE,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                UNIQUE(request_id, chat_id, message_id)
            );
            CREATE TABLE IF NOT EXISTS routes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                points INTEGER NOT NULL CHECK(points > 0),
                active INTEGER NOT NULL DEFAULT 1,
                category TEXT
                    CHECK(category IS NULL OR category IN ('Arkose', 'ENSTA gym', 'Pan', 'Outdoors')),
                zone_points INTEGER
                    CHECK(zone_points IS NULL OR (zone_points > 0 AND zone_points < points)),
                created_by_id INTEGER,
                created_by_name TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                expires_at TEXT
            );
            CREATE TABLE IF NOT EXISTS route_photos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                route_id INTEGER NOT NULL REFERENCES routes(id) ON DELETE CASCADE,
                file_id TEXT NOT NULL,
                media_type TEXT NOT NULL DEFAULT 'photo'
                    CHECK(media_type IN ('photo', 'document')),
                added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_route_photos_route_id
                ON route_photos(route_id, id);
            CREATE TABLE IF NOT EXISTS submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL REFERENCES students(telegram_id),
                route_id INTEGER NOT NULL REFERENCES routes(id),
                video_file_id TEXT NOT NULL,
                media_type TEXT NOT NULL DEFAULT 'video',
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'approved', 'rejected')),
                is_zone INTEGER NOT NULL DEFAULT 0,
                awarded_points INTEGER,
                rejection_reason TEXT,
                submitted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                reviewed_at TEXT,
                reviewer_id INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_submissions_student_route_status
                ON submissions(telegram_id, route_id, status);
            CREATE TABLE IF NOT EXISTS admin_review_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submission_id INTEGER NOT NULL REFERENCES submissions(id) ON DELETE CASCADE,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                is_caption INTEGER NOT NULL DEFAULT 1,
                UNIQUE(submission_id, chat_id, message_id)
            );
            CREATE TABLE IF NOT EXISTS routesetters (
                telegram_id INTEGER PRIMARY KEY,
                added_by INTEGER,
                added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS challenges (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                description TEXT,
                points INTEGER NOT NULL CHECK(points > 0),
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS challenge_photos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                challenge_id INTEGER NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
                file_id TEXT NOT NULL,
                media_type TEXT NOT NULL DEFAULT 'photo'
                    CHECK(media_type IN ('photo', 'document')),
                added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_challenge_photos_challenge_id
                ON challenge_photos(challenge_id, id);
            CREATE TABLE IF NOT EXISTS challenge_submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL REFERENCES students(telegram_id),
                challenge_id INTEGER NOT NULL REFERENCES challenges(id) ON DELETE CASCADE,
                video_file_id TEXT NOT NULL,
                media_type TEXT NOT NULL DEFAULT 'video',
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'approved', 'rejected')),
                rejection_reason TEXT,
                submitted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                reviewed_at TEXT,
                reviewer_id INTEGER
            );
            CREATE INDEX IF NOT EXISTS idx_challenge_submissions_student_chal_status
                ON challenge_submissions(telegram_id, challenge_id, status);
            CREATE UNIQUE INDEX IF NOT EXISTS idx_challenge_submissions_pending_unique
                ON challenge_submissions(telegram_id, challenge_id)
                WHERE status = 'pending';
            CREATE UNIQUE INDEX IF NOT EXISTS idx_challenge_submissions_approved_unique
                ON challenge_submissions(telegram_id, challenge_id)
                WHERE status = 'approved';
            CREATE TABLE IF NOT EXISTS admin_challenge_review_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submission_id INTEGER NOT NULL REFERENCES challenge_submissions(id) ON DELETE CASCADE,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                is_caption INTEGER NOT NULL DEFAULT 1,
                UNIQUE(submission_id, chat_id, message_id)
            );
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                actor_id INTEGER NOT NULL,
                actor_name TEXT NOT NULL,
                actor_role TEXT NOT NULL
                    CHECK(actor_role IN ('unregistered', 'climber', 'routesetter', 'admin')),
                action TEXT NOT NULL,
                target_type TEXT,
                target_id INTEGER,
                details TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_audit_logs_id_desc
                ON audit_logs(id DESC);
            CREATE INDEX IF NOT EXISTS idx_audit_logs_role
                ON audit_logs(actor_role, id DESC);
            CREATE INDEX IF NOT EXISTS idx_audit_logs_actor
                ON audit_logs(actor_id, id DESC);
            CREATE TABLE IF NOT EXISTS league_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS holiday_intervals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at TEXT NOT NULL,
                ended_at TEXT
            );
            CREATE TABLE IF NOT EXISTS duos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                creator_id INTEGER NOT NULL REFERENCES students(telegram_id),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS duo_members (
                duo_id INTEGER NOT NULL REFERENCES duos(id) ON DELETE CASCADE,
                telegram_id INTEGER PRIMARY KEY REFERENCES students(telegram_id),
                joined_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS duo_join_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                duo_id INTEGER NOT NULL REFERENCES duos(id) ON DELETE CASCADE,
                requester_id INTEGER NOT NULL REFERENCES students(telegram_id),
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'approved', 'rejected')),
                requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                reviewed_at TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_duo_join_requests_pending_unique
                ON duo_join_requests(duo_id, requester_id)
                WHERE status = 'pending';
            CREATE TABLE IF NOT EXISTS point_adjustments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL REFERENCES students(telegram_id),
                delta INTEGER NOT NULL,
                reason TEXT,
                admin_id INTEGER,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_point_adjustments_student
                ON point_adjustments(telegram_id, id);
            CREATE TABLE IF NOT EXISTS holiday_submissions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL REFERENCES students(telegram_id),
                file_id TEXT NOT NULL,
                media_type TEXT NOT NULL DEFAULT 'video'
                    CHECK(media_type IN ('video', 'video_note', 'document', 'animation', 'photo')),
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'approved', 'rejected')),
                awarded_points INTEGER,
                rejection_reason TEXT,
                submitted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                reviewed_at TEXT,
                reviewer_id INTEGER
            );
            CREATE UNIQUE INDEX IF NOT EXISTS idx_holiday_submissions_pending_unique
                ON holiday_submissions(telegram_id)
                WHERE status = 'pending';
            CREATE UNIQUE INDEX IF NOT EXISTS idx_holiday_submissions_approved_unique
                ON holiday_submissions(telegram_id)
                WHERE status = 'approved';
            CREATE TABLE IF NOT EXISTS admin_holiday_review_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                submission_id INTEGER NOT NULL REFERENCES holiday_submissions(id) ON DELETE CASCADE,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                is_caption INTEGER NOT NULL DEFAULT 1,
                UNIQUE(submission_id, chat_id, message_id)
            );
            """
        )

        student_cols = self._table_columns("students")
        if "username" not in student_cols:
            self._connection.execute("ALTER TABLE students ADD COLUMN username TEXT")
        for col_name, col_ddl in (
            ("level", "TEXT"),
            ("arkose_link", "TEXT"),
            ("pub_full_name", "INTEGER NOT NULL DEFAULT 1"),
            ("pub_email", "INTEGER NOT NULL DEFAULT 0"),
            ("pub_level", "INTEGER NOT NULL DEFAULT 1"),
            ("pub_arkose", "INTEGER NOT NULL DEFAULT 1"),
            ("pub_history", "INTEGER NOT NULL DEFAULT 1"),
        ):
            if col_name not in student_cols:
                self._connection.execute(
                    f"ALTER TABLE students ADD COLUMN {col_name} {col_ddl}"
                )

        # Migrate registration_requests if an older schema had username NOT NULL
        reg_req_info = self._connection.execute(
            "PRAGMA table_info(registration_requests)"
        ).fetchall()
        if any(row["name"] == "username" and int(row["notnull"]) == 1 for row in reg_req_info):
            self._connection.executescript(
                """
                PRAGMA foreign_keys = OFF;
                ALTER TABLE registration_requests RENAME TO _old_registration_requests;
                CREATE TABLE registration_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    telegram_id INTEGER NOT NULL REFERENCES students(telegram_id),
                    full_name TEXT NOT NULL,
                    username TEXT,
                    email TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending'
                        CHECK(status IN ('pending', 'approved', 'rejected')),
                    rejection_reason TEXT,
                    requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    reviewed_at TEXT,
                    reviewer_id INTEGER
                );
                INSERT INTO registration_requests
                    (id, telegram_id, full_name, username, email, status,
                     rejection_reason, requested_at, reviewed_at, reviewer_id)
                SELECT id, telegram_id, full_name, username, email, status,
                       rejection_reason, requested_at, reviewed_at, reviewer_id
                FROM _old_registration_requests;
                DROP TABLE _old_registration_requests;
                PRAGMA foreign_keys = ON;
                """
            )

        route_cols = self._table_columns("routes")
        if "category" not in route_cols:
            self._connection.execute("ALTER TABLE routes ADD COLUMN category TEXT")
        if "zone_points" not in route_cols:
            self._connection.execute("ALTER TABLE routes ADD COLUMN zone_points INTEGER")
        if "created_by_id" not in route_cols:
            self._connection.execute("ALTER TABLE routes ADD COLUMN created_by_id INTEGER")
        if "created_by_name" not in route_cols:
            self._connection.execute("ALTER TABLE routes ADD COLUMN created_by_name TEXT")
        if "created_at" not in route_cols:
            self._connection.execute("ALTER TABLE routes ADD COLUMN created_at TEXT")
        if "expires_at" not in route_cols:
            self._connection.execute("ALTER TABLE routes ADD COLUMN expires_at TEXT")

        sub_cols = self._table_columns("submissions")
        if "video_file_id" not in sub_cols and "photo_file_id" in sub_cols:
            self._connection.execute(
                "ALTER TABLE submissions RENAME COLUMN photo_file_id TO video_file_id"
            )
        for col_name, col_ddl in (
            ("reviewer_id", "INTEGER"),
            ("media_type", "TEXT NOT NULL DEFAULT 'video'"),
            ("rejection_reason", "TEXT"),
            ("is_zone", "INTEGER NOT NULL DEFAULT 0"),
            ("awarded_points", "INTEGER"),
            ("period_index", "INTEGER"),
            ("week_index", "INTEGER"),
        ):
            if col_name not in sub_cols:
                self._connection.execute(
                    f"ALTER TABLE submissions ADD COLUMN {col_name} {col_ddl}"
                )

        self._connection.execute("DROP INDEX IF EXISTS idx_submissions_active_unique")
        try:
            self._connection.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_submissions_pending_unique
                    ON submissions(telegram_id, route_id)
                    WHERE status = 'pending'
                """
            )
            self._connection.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_submissions_top_unique
                    ON submissions(telegram_id, route_id)
                    WHERE status = 'approved' AND is_zone = 0
                """
            )
        except sqlite3.IntegrityError:
            LOGGER.warning("Existing duplicate active submissions prevented unique index creation")

        # Initialize default league settings if not present
        earliest_row = self._connection.execute(
            """
            SELECT MIN(ts) AS min_ts FROM (
                SELECT MIN(submitted_at) AS ts FROM submissions
                UNION ALL
                SELECT MIN(created_at) AS ts FROM routes
                UNION ALL
                SELECT MIN(registered_at) AS ts FROM students
            ) WHERE ts IS NOT NULL
            """
        ).fetchone()
        default_start = (
            str(earliest_row["min_ts"])
            if (earliest_row and earliest_row["min_ts"])
            else _utc_now_str()
        )
        default_settings = (
            ("league_start_at", default_start),
            ("streak_base_points", str(DEFAULT_STREAK_BASE_POINTS)),
            ("duo_weekly_bonus_points", str(DEFAULT_DUO_WEEKLY_BONUS_POINTS)),
            ("holiday_climb_points", str(DEFAULT_HOLIDAY_CLIMB_POINTS)),
            ("holiday_mode", "0"),
        )
        self._connection.executemany(
            "INSERT OR IGNORE INTO league_settings (key, value) VALUES (?, ?)",
            default_settings,
        )
        self._connection.commit()

    def register_student(
        self,
        telegram_id: int,
        full_name: str,
        email: str,
        username: Optional[str] = None,
        *,
        level: Any = _UNSET,
        arkose_link: Any = _UNSET,
    ) -> None:
        cleaned_name = _sanitize_single_line(full_name)
        if not cleaned_name:
            raise ValueError("full_name cannot be empty")
        cleaned_username = _clean_optional_username(username)
        existing = self.get_student(telegram_id)
        if level is _UNSET:
            cleaned_level = str(existing["level"]) if (existing and existing["level"]) else None
        else:
            cleaned_level = (
                _sanitize_single_line(str(level))
                if (level is not None and _sanitize_single_line(str(level)))
                else None
            )
        if arkose_link is _UNSET:
            cleaned_arkose = (
                str(existing["arkose_link"])
                if (existing and existing["arkose_link"])
                else None
            )
        else:
            cleaned_arkose = (
                _sanitize_single_line(str(arkose_link))
                if (arkose_link is not None and _sanitize_single_line(str(arkose_link)))
                else None
            )
        self._connection.execute(
            """
            INSERT INTO students (telegram_id, full_name, username, email, level, arkose_link)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(telegram_id) DO UPDATE SET
                full_name = excluded.full_name,
                username = excluded.username,
                email = excluded.email,
                level = excluded.level,
                arkose_link = excluded.arkose_link
            """,
            (
                telegram_id,
                cleaned_name,
                cleaned_username,
                email.strip().lower(),
                cleaned_level,
                cleaned_arkose,
            ),
        )
        self._connection.commit()

    def update_student_username(
        self, telegram_id: int, username: Optional[str]
    ) -> bool:
        """Directly updates a student's optional username without requiring admin review."""
        if not self.is_registered(telegram_id):
            return False
        cleaned_username = _clean_optional_username(username)
        cursor = self._connection.execute(
            "UPDATE students SET username = ? WHERE telegram_id = ?",
            (cleaned_username, telegram_id),
        )
        self._connection.commit()
        return cursor.rowcount > 0

    def update_student_profile_extras(
        self,
        telegram_id: int,
        *,
        username: Any = _UNSET,
        level: Any = _UNSET,
        arkose_link: Any = _UNSET,
    ) -> bool:
        """Directly updates a student's non-restricted profile fields (username, level, arkose_link)."""
        existing = self.get_student(telegram_id)
        if existing is None:
            return False
        new_username = (
            existing["username"]
            if username is _UNSET
            else _clean_optional_username(username)
        )
        if level is _UNSET:
            new_level = existing["level"]
        elif level is None:
            new_level = None
        else:
            s_lvl = _sanitize_single_line(str(level))
            new_level = s_lvl if s_lvl else None
        if arkose_link is _UNSET:
            new_arkose = existing["arkose_link"]
        elif arkose_link is None:
            new_arkose = None
        else:
            s_ark = _sanitize_single_line(str(arkose_link))
            new_arkose = s_ark if s_ark else None

        cursor = self._connection.execute(
            """
            UPDATE students
            SET username = ?, level = ?, arkose_link = ?
            WHERE telegram_id = ?
            """,
            (new_username, new_level, new_arkose, telegram_id),
        )
        self._connection.commit()
        return cursor.rowcount > 0

    def update_student_privacy(
        self,
        telegram_id: int,
        *,
        pub_full_name: Optional[bool] = None,
        pub_email: Optional[bool] = None,
        pub_level: Optional[bool] = None,
        pub_arkose: Optional[bool] = None,
        pub_history: Optional[bool] = None,
    ) -> bool:
        """Updates a student's per-field public visibility settings."""
        existing = self.get_student(telegram_id)
        if existing is None:
            return False
        new_pub_name = (
            int(existing["pub_full_name"])
            if pub_full_name is None
            else (1 if pub_full_name else 0)
        )
        new_pub_email = (
            int(existing["pub_email"])
            if pub_email is None
            else (1 if pub_email else 0)
        )
        new_pub_level = (
            int(existing["pub_level"])
            if pub_level is None
            else (1 if pub_level else 0)
        )
        new_pub_arkose = (
            int(existing["pub_arkose"])
            if pub_arkose is None
            else (1 if pub_arkose else 0)
        )
        new_pub_history = (
            int(existing["pub_history"])
            if pub_history is None
            else (1 if pub_history else 0)
        )
        cursor = self._connection.execute(
            """
            UPDATE students
            SET pub_full_name = ?, pub_email = ?, pub_level = ?, pub_arkose = ?, pub_history = ?
            WHERE telegram_id = ?
            """,
            (
                new_pub_name,
                new_pub_email,
                new_pub_level,
                new_pub_arkose,
                new_pub_history,
                telegram_id,
            ),
        )
        self._connection.commit()
        return cursor.rowcount > 0

    def find_student(self, query: str) -> Optional[sqlite3.Row]:
        """Finds a student by numeric telegram_id, @username, or case-insensitive full_name."""
        cleaned = _sanitize_single_line(query.strip())
        if not cleaned:
            return None
        stripped_id = cleaned.lstrip("#")
        if stripped_id.isascii() and stripped_id.isdigit():
            by_id = self.get_student(int(stripped_id))
            if by_id is not None:
                return by_id
        uname = cleaned.lstrip("@")
        row = self._connection.execute(
            f"SELECT {_STUDENT_COLS} FROM students WHERE LOWER(username) = LOWER(?) LIMIT 1",
            (uname,),
        ).fetchone()
        if row is not None:
            return row
        return self._connection.execute(
            f"SELECT {_STUDENT_COLS} FROM students WHERE LOWER(full_name) = LOWER(?) LIMIT 1",
            (cleaned,),
        ).fetchone()

    def get_student(self, telegram_id: int) -> Optional[sqlite3.Row]:
        return self._connection.execute(
            f"SELECT {_STUDENT_COLS} FROM students WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()

    def is_registered(self, telegram_id: int) -> bool:
        return (
            self._connection.execute(
                "SELECT 1 FROM students WHERE telegram_id = ?", (telegram_id,)
            ).fetchone()
            is not None
        )

    def get_all_students(self) -> list[sqlite3.Row]:
        return list(
            self._connection.execute(
                f"SELECT {_STUDENT_COLS} FROM students ORDER BY registered_at"
            )
        )

    def get_pending_registration_request(self, telegram_id: int) -> Optional[sqlite3.Row]:
        return self._connection.execute(
            """
            SELECT id, telegram_id, full_name, username, email, status, requested_at
            FROM registration_requests
            WHERE telegram_id = ? AND status = 'pending'
            ORDER BY id DESC
            LIMIT 1
            """,
            (telegram_id,),
        ).fetchone()

    def create_registration_request(
        self,
        telegram_id: int,
        full_name: str,
        username: Optional[str],
        email: str,
    ) -> int:
        if not self.is_registered(telegram_id):
            raise ValueError("student is not registered yet")
        cleaned_name = _sanitize_single_line(full_name)
        if not cleaned_name:
            raise ValueError("name cannot be empty")
        cleaned_username = _clean_optional_username(username)
        if self.get_pending_registration_request(telegram_id) is not None:
            raise ValueError("already_pending")
        cursor = self._connection.execute(
            """
            INSERT INTO registration_requests (telegram_id, full_name, username, email)
            VALUES (?, ?, ?, ?)
            """,
            (telegram_id, cleaned_name, cleaned_username, email.strip().lower()),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    def get_registration_request(self, request_id: int) -> Optional[sqlite3.Row]:
        return self._connection.execute(
            f"{_REG_REQUEST_SELECT} WHERE rr.id = ?",
            (request_id,),
        ).fetchone()

    def list_registration_requests(
        self, status: Optional[str] = "pending"
    ) -> list[sqlite3.Row]:
        query = _REG_REQUEST_SELECT
        params: list[Any] = []
        if status and status != "all":
            query += " WHERE rr.status = ?"
            params.append(status)
        query += " ORDER BY rr.id"
        return list(self._connection.execute(query, params))

    def review_registration_request(
        self,
        request_id: int,
        status: str,
        reviewer_id: Optional[int] = None,
        rejection_reason: Optional[str] = None,
    ) -> Optional[sqlite3.Row]:
        if status not in {"approved", "rejected"}:
            raise ValueError("invalid review status")
        reason = rejection_reason.strip() if rejection_reason else None
        cursor = self._connection.execute(
            """
            UPDATE registration_requests
            SET status = ?, reviewed_at = CURRENT_TIMESTAMP, reviewer_id = ?,
                rejection_reason = ?
            WHERE id = ? AND status = 'pending'
            """,
            (status, reviewer_id, reason, request_id),
        )
        if cursor.rowcount == 0:
            self._connection.commit()
            return None
        req = self.get_registration_request(request_id)
        if req is not None and status == "approved":
            self._connection.execute(
                """
                UPDATE students
                SET full_name = ?, username = ?, email = ?
                WHERE telegram_id = ?
                """,
                (
                    str(req["full_name"]),
                    req["username"],
                    str(req["email"]),
                    int(req["telegram_id"]),
                ),
            )
        self._connection.commit()
        return self.get_registration_request(request_id)

    def record_admin_reg_request_message(
        self, request_id: int, chat_id: int, message_id: int
    ) -> None:
        self._connection.execute(
            """
            INSERT OR IGNORE INTO admin_reg_request_messages (request_id, chat_id, message_id)
            VALUES (?, ?, ?)
            """,
            (request_id, chat_id, message_id),
        )
        self._connection.commit()

    def get_admin_reg_request_messages(self, request_id: int) -> list[sqlite3.Row]:
        return list(
            self._connection.execute(
                "SELECT chat_id, message_id FROM admin_reg_request_messages WHERE request_id = ?",
                (request_id,),
            )
        )

    def delete_admin_reg_request_messages(self, request_id: int) -> None:
        self._connection.execute(
            "DELETE FROM admin_reg_request_messages WHERE request_id = ?", (request_id,)
        )
        self._connection.commit()

    def deactivate_expired_routes(self, now: Optional[str] = None) -> int:
        """Automatically deactivates any active route whose expires_at <= now (UTC)."""
        cutoff = now if now is not None else _utc_now_str()
        cursor = self._connection.execute(
            """
            UPDATE routes
            SET active = 0
            WHERE active = 1 AND expires_at IS NOT NULL AND expires_at <= ?
            """,
            (cutoff,),
        )
        if cursor.rowcount > 0:
            self._connection.commit()
        return int(cursor.rowcount)

    def add_route(
        self,
        name: str,
        points: int,
        category: Optional[str] = None,
        photos: Optional[Sequence[tuple[str, str] | str]] = None,
        zone_points: Optional[int] = None,
        *,
        created_by_id: Optional[int] = None,
        created_by_name: Optional[str] = None,
        active_days: Any = _UNSET,
        expires_at: Any = _UNSET,
    ) -> int:
        cleaned_name = _sanitize_single_line(name)
        if not cleaned_name:
            raise ValueError("route name cannot be empty")
        normalized_category: Optional[str] = None
        if category is not None:
            normalized_category = normalize_route_category(category)
            if normalized_category is None:
                raise ValueError("invalid route category")
        if zone_points is not None and (zone_points <= 0 or zone_points >= points):
            raise ValueError("zone_points must be between 1 and points - 1")

        if expires_at is not _UNSET:
            resolved_expires_at: Optional[str] = str(expires_at) if expires_at is not None else None
        elif active_days is _UNSET:
            resolved_expires_at = _utc_after_days_str(DEFAULT_ROUTE_ACTIVE_DAYS)
        elif active_days is None:
            resolved_expires_at = None
        else:
            days_int = int(active_days)
            if days_int <= 0 or days_int > MAX_ROUTE_ACTIVE_DAYS:
                raise ValueError(f"active_days must be between 1 and {MAX_ROUTE_ACTIVE_DAYS}")
            resolved_expires_at = _utc_after_days_str(days_int)

        cleaned_creator = (
            _sanitize_single_line(created_by_name)
            if created_by_name is not None and created_by_name.strip()
            else None
        )
        creator_id = int(created_by_id) if created_by_id is not None else None

        validated_photos: list[tuple[str, str]] = []
        for item in photos or ():
            media_type, file_id = ("photo", item) if isinstance(item, str) else item
            if media_type not in {"photo", "document"}:
                raise ValueError("invalid photo media_type")
            if not file_id or not file_id.strip():
                raise ValueError("photo file_id cannot be empty")
            validated_photos.append((media_type, file_id.strip()))

        created_at = _utc_now_str()
        cursor = self._connection.execute(
            """
            INSERT INTO routes
                (name, points, category, zone_points, created_by_id, created_by_name, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cleaned_name,
                points,
                normalized_category,
                zone_points,
                creator_id,
                cleaned_creator,
                created_at,
                resolved_expires_at,
            ),
        )
        route_id = int(cursor.lastrowid)
        if validated_photos:
            self._connection.executemany(
                "INSERT INTO route_photos (route_id, file_id, media_type) VALUES (?, ?, ?)",
                [(route_id, fid, mtype) for mtype, fid in validated_photos],
            )
        self._connection.commit()
        return route_id

    def update_route(
        self,
        route_id: int,
        *,
        name: Optional[str] = None,
        points: Optional[int] = None,
        category: Any = _UNSET,
        zone_points: Any = _UNSET,
        active: Optional[bool] = None,
        active_days: Any = _UNSET,
        expires_at: Any = _UNSET,
    ) -> Optional[Route]:
        """Updates any combination of route fields (excluding creator) and returns the updated Route."""
        route = self.get_route(route_id)
        if route is None:
            return None

        new_name = route.name if name is None else _sanitize_single_line(name)
        if not new_name:
            raise ValueError("route name cannot be empty")

        new_points = route.points if points is None else int(points)
        if new_points <= 0:
            raise ValueError("points must be positive")

        if category is _UNSET:
            new_category = route.category
        elif category is None:
            new_category = None
        else:
            new_category = normalize_route_category(str(category))
            if new_category is None:
                raise ValueError("invalid route category")

        if zone_points is _UNSET:
            new_zone = route.zone_points
            if new_zone is not None and new_zone >= new_points:
                new_zone = None
        else:
            new_zone = zone_points
            if new_zone is not None and (new_zone <= 0 or new_zone >= new_points):
                raise ValueError("zone_points must be between 1 and points - 1")

        new_active = route.active if active is None else bool(active)

        if expires_at is not _UNSET:
            new_expires_at: Optional[str] = str(expires_at) if expires_at is not None else None
        elif active_days is not _UNSET:
            if active_days is None:
                new_expires_at = None
            else:
                days_int = int(active_days)
                if days_int <= 0 or days_int > MAX_ROUTE_ACTIVE_DAYS:
                    raise ValueError(
                        f"active_days must be between 1 and {MAX_ROUTE_ACTIVE_DAYS}"
                    )
                new_expires_at = _utc_after_days_str(days_int)
        else:
            new_expires_at = route.expires_at
            # If manually reactivating an expired route without setting a new duration,
            # clear the past expiration so it stays active until explicitly changed/deactivated.
            if (
                active is True
                and new_expires_at is not None
                and new_expires_at <= _utc_now_str()
            ):
                new_expires_at = None

        self._connection.execute(
            """
            UPDATE routes
            SET name = ?, points = ?, category = ?, zone_points = ?, active = ?, expires_at = ?
            WHERE id = ?
            """,
            (
                new_name,
                new_points,
                new_category,
                new_zone,
                1 if new_active else 0,
                new_expires_at,
                route_id,
            ),
        )
        self._connection.commit()
        return self.get_route(route_id)

    def delete_route(self, route_id: int) -> Optional[dict[str, Any]]:
        """Permanently deletes a route and all associated submissions, photos, and review messages."""
        existing = self.get_route(route_id)
        if existing is None:
            return None
        admin_msgs = list(
            self._connection.execute(
                """
                SELECT arm.chat_id, arm.message_id, arm.is_caption
                FROM admin_review_messages arm
                JOIN submissions s ON s.id = arm.submission_id
                WHERE s.route_id = ?
                """,
                (route_id,),
            )
        )
        sub_cursor = self._connection.execute(
            "DELETE FROM submissions WHERE route_id = ?", (route_id,)
        )
        deleted_submissions = int(sub_cursor.rowcount)
        self._connection.execute("DELETE FROM route_photos WHERE route_id = ?", (route_id,))
        self._connection.execute("DELETE FROM routes WHERE id = ?", (route_id,))
        self._connection.commit()
        return {
            "route": existing,
            "deleted_submissions": deleted_submissions,
            "admin_messages": admin_msgs,
        }

    def set_route_zone_points(self, route_id: int, zone_points: Optional[int]) -> bool:
        return self.update_route(route_id, zone_points=zone_points) is not None

    def add_route_photo(
        self, route_id: int, file_id: str, media_type: str = "photo"
    ) -> int:
        if self.get_route(route_id) is None:
            raise ValueError("route not found")
        if media_type not in {"photo", "document"}:
            raise ValueError("invalid photo media_type")
        if not file_id or not file_id.strip():
            raise ValueError("photo file_id cannot be empty")
        cursor = self._connection.execute(
            "INSERT INTO route_photos (route_id, file_id, media_type) VALUES (?, ?, ?)",
            (route_id, file_id.strip(), media_type),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    def clear_route_photos(self, route_id: int) -> int:
        """Removes all pictures attached to route_id and returns the count removed."""
        cursor = self._connection.execute(
            "DELETE FROM route_photos WHERE route_id = ?",
            (route_id,),
        )
        self._connection.commit()
        return int(cursor.rowcount)

    def get_route_photos(self, route_id: int) -> list[sqlite3.Row]:
        return list(
            self._connection.execute(
                """
                SELECT id, route_id, file_id, media_type, added_at
                FROM route_photos
                WHERE route_id = ?
                ORDER BY id
                """,
                (route_id,),
            )
        )

    def set_route_category(self, route_id: int, category: str) -> bool:
        return self.update_route(route_id, category=category) is not None

    def set_route_active(self, route_id: int, active: bool) -> bool:
        return self.update_route(route_id, active=active) is not None

    def list_routes(
        self, active_only: bool = True, category: Optional[str] = None
    ) -> list[Route]:
        self.deactivate_expired_routes()
        conditions: list[str] = []
        params: list[Any] = []
        if active_only:
            conditions.append("r.active = 1")
        if category is not None:
            normalized = normalize_route_category(category)
            if normalized is None:
                raise ValueError("invalid route category")
            conditions.append("r.category = ?")
            params.append(normalized)
        where_clause = f" WHERE {' AND '.join(conditions)}" if conditions else ""
        query = f"{_ROUTE_SELECT} {where_clause} GROUP BY r.id ORDER BY r.id"
        return [_row_to_route(row) for row in self._connection.execute(query, params)]

    def get_route(self, route_id: int) -> Optional[Route]:
        self.deactivate_expired_routes()
        row = self._connection.execute(
            f"{_ROUTE_SELECT} WHERE r.id = ? GROUP BY r.id",
            (route_id,),
        ).fetchone()
        return _row_to_route(row) if row is not None else None

    def get_route_details(
        self, route_id: int, telegram_id: Optional[int] = None
    ) -> Optional[dict[str, Any]]:
        route = self.get_route(route_id)
        if route is None:
            return None
        photos = self.get_route_photos(route_id)
        counts_row = self._connection.execute(
            """
            SELECT
                COUNT(DISTINCT CASE WHEN status = 'approved' AND COALESCE(is_zone, 0) = 0 THEN telegram_id END) AS completions_count,
                COUNT(DISTINCT CASE WHEN status = 'approved' AND COALESCE(is_zone, 0) = 1 THEN telegram_id END) AS zones_count,
                SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending_count
            FROM submissions
            WHERE route_id = ?
            """,
            (route_id,),
        ).fetchone()
        return {
            "route": route,
            "photos": [dict(p) for p in photos],
            "completions_count": int(counts_row["completions_count"] or 0) if counts_row else 0,
            "zones_count": int(counts_row["zones_count"] or 0) if counts_row else 0,
            "pending_count": int(counts_row["pending_count"] or 0) if counts_row else 0,
            "user_status": (
                self.get_student_route_status(telegram_id, route_id)
                if telegram_id is not None
                else None
            ),
        }

    def get_student_route_status(self, telegram_id: int, route_id: int) -> Optional[str]:
        """Returns 'approved' (top), 'pending', or 'zone' for a student on route_id, or None."""
        row = self._connection.execute(
            """
            SELECT status, COALESCE(is_zone, 0) AS is_zone
            FROM submissions
            WHERE telegram_id = ? AND route_id = ? AND status IN ('approved', 'pending')
            ORDER BY CASE
                WHEN status = 'approved' AND COALESCE(is_zone, 0) = 0 THEN 1
                WHEN status = 'pending' THEN 2
                ELSE 3
            END
            LIMIT 1
            """,
            (telegram_id, route_id),
        ).fetchone()
        if row is None:
            return None
        if str(row["status"]) == "approved" and int(row["is_zone"]) == 1:
            return "zone"
        return str(row["status"])

    def get_student_route_statuses(self, telegram_id: int) -> dict[int, str]:
        """Returns mapping of route_id -> 'approved' | 'pending' | 'zone' for a student."""
        rows = self._connection.execute(
            """
            SELECT route_id, status, COALESCE(is_zone, 0) AS is_zone
            FROM submissions
            WHERE telegram_id = ? AND status IN ('approved', 'pending')
            ORDER BY CASE
                WHEN status = 'approved' AND COALESCE(is_zone, 0) = 1 THEN 1
                WHEN status = 'pending' THEN 2
                WHEN status = 'approved' AND COALESCE(is_zone, 0) = 0 THEN 3
            END
            """,
            (telegram_id,),
        ).fetchall()
        statuses: dict[int, str] = {}
        for row in rows:
            st = (
                "zone"
                if (str(row["status"]) == "approved" and int(row["is_zone"]) == 1)
                else str(row["status"])
            )
            statuses[int(row["route_id"])] = st
        return statuses

    def get_student_route_zone_points(self, telegram_id: int, route_id: int) -> int:
        row = self._connection.execute(
            """
            SELECT MAX(COALESCE(s.awarded_points, r.zone_points, 0)) AS pts
            FROM submissions s
            JOIN routes r ON r.id = s.route_id
            WHERE s.telegram_id = ? AND s.route_id = ?
              AND s.status = 'approved' AND COALESCE(s.is_zone, 0) = 1
            """,
            (telegram_id, route_id),
        ).fetchone()
        return int(row["pts"] or 0) if row else 0

    def create_submission(
        self,
        telegram_id: int,
        route_id: int,
        video_file_id: str,
        media_type: str = "video",
        *,
        submitted_at: Optional[str] = None,
    ) -> int:
        if self.is_holiday_mode():
            raise ValueError("holiday_mode_active")
        route = self.get_route(route_id)
        if route is None or not route.active:
            raise ValueError("route is not active")
        existing_status = self.get_student_route_status(telegram_id, route_id)
        if existing_status == "approved":
            raise ValueError("already_approved")
        if existing_status == "pending":
            raise ValueError("already_pending")
        if media_type not in {"video", "video_note", "document", "animation"}:
            raise ValueError("invalid media_type")
        if not video_file_id or not video_file_id.strip():
            raise ValueError("video_file_id cannot be empty")
        sub_ts = submitted_at if submitted_at is not None else _utc_now_str()
        p_idx = self.get_period_index(sub_ts)
        w_idx = self.get_week_index(sub_ts)
        cursor = self._connection.execute(
            """
            INSERT INTO submissions
                (telegram_id, route_id, video_file_id, media_type, submitted_at, period_index, week_index)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (telegram_id, route_id, video_file_id, media_type, sub_ts, p_idx, w_idx),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    def withdraw_pending_submission(
        self, telegram_id: int, route_id: int
    ) -> Optional[dict[str, Any]]:
        """Deletes a student's pending submission for route_id and returns its metadata."""
        row = self._connection.execute(
            """
            SELECT s.id, s.route_id, r.name AS route_name, s.telegram_id
            FROM submissions s
            JOIN routes r ON r.id = s.route_id
            WHERE s.telegram_id = ? AND s.route_id = ? AND s.status = 'pending'
            """,
            (telegram_id, route_id),
        ).fetchone()
        if row is None:
            return None
        submission_id = int(row["id"])
        admin_msgs = self.get_admin_review_messages(submission_id)
        self._connection.execute(
            "DELETE FROM submissions WHERE id = ? AND status = 'pending'",
            (submission_id,),
        )
        self._connection.commit()
        return {
            "id": submission_id,
            "route_id": int(row["route_id"]),
            "route_name": str(row["route_name"]),
            "telegram_id": int(row["telegram_id"]),
            "admin_messages": admin_msgs,
        }

    def get_submission(self, submission_id: int) -> Optional[sqlite3.Row]:
        return self._connection.execute(
            f"{_SUBMISSION_SELECT} WHERE s.id = ?",
            (submission_id,),
        ).fetchone()

    def pending_submissions(self) -> list[sqlite3.Row]:
        return list(
            self._connection.execute(
                f"{_SUBMISSION_SELECT} WHERE s.status = 'pending' ORDER BY s.submitted_at, s.id"
            )
        )

    def all_submissions(self, status_filter: Optional[str] = None) -> list[sqlite3.Row]:
        flt = (status_filter or "all").strip().lower()
        where_map = {
            "pending": " WHERE s.status = 'pending'",
            "approved": " WHERE s.status = 'approved' AND COALESCE(s.is_zone, 0) = 0",
            "top": " WHERE s.status = 'approved' AND COALESCE(s.is_zone, 0) = 0",
            "zone": " WHERE s.status = 'approved' AND COALESCE(s.is_zone, 0) = 1",
            "rejected": " WHERE s.status = 'rejected'",
            "all": "",
        }
        if flt not in where_map:
            raise ValueError("invalid status filter")
        return list(
            self._connection.execute(f"{_SUBMISSION_SELECT}{where_map[flt]} ORDER BY s.id DESC")
        )

    def review_submission(
        self,
        submission_id: int,
        status: str,
        reviewer_id: Optional[int] = None,
        rejection_reason: Optional[str] = None,
        *,
        is_zone: bool = False,
        awarded_points: Optional[int] = None,
    ) -> Optional[sqlite3.Row]:
        if status not in {"approved", "zone", "rejected"}:
            raise ValueError("invalid review status")
        sub = self.get_submission(submission_id)
        if sub is None or str(sub["status"]) != "pending":
            return None

        route_points = int(sub["points"])
        preset_zone = int(sub["zone_points"]) if sub["zone_points"] is not None else None
        zone_mode = is_zone or status == "zone"
        reason = rejection_reason.strip() if rejection_reason else None

        if status == "rejected":
            db_status, db_is_zone, pts = "rejected", 0, None
        elif zone_mode:
            if preset_zone is None or preset_zone <= 0 or preset_zone >= route_points:
                raise ValueError("route has no zone points configured")
            if awarded_points is not None and awarded_points != preset_zone:
                raise ValueError("custom zone points are not allowed; use route zone_points")
            db_status, db_is_zone, pts = "approved", 1, preset_zone
        else:
            conflict = self._connection.execute(
                """
                SELECT id FROM submissions
                WHERE telegram_id = ? AND route_id = ? AND id != ?
                  AND status = 'approved' AND COALESCE(is_zone, 0) = 0
                LIMIT 1
                """,
                (int(sub["telegram_id"]), int(sub["route_id"]), submission_id),
            ).fetchone()
            if conflict is not None:
                return None
            db_status, db_is_zone = "approved", 0
            pts = route_points

        cursor = self._connection.execute(
            """
            UPDATE submissions
            SET status = ?, is_zone = ?, awarded_points = ?,
                reviewed_at = CURRENT_TIMESTAMP, reviewer_id = ?,
                rejection_reason = ?
            WHERE id = ? AND status = 'pending'
            """,
            (db_status, db_is_zone, pts, reviewer_id, reason, submission_id),
        )
        self._connection.commit()
        return self.get_submission(submission_id) if cursor.rowcount > 0 else None

    def reopen_submission(self, submission_id: int) -> tuple[Optional[sqlite3.Row], Optional[str]]:
        """Reopens an approved/rejected submission back to pending if no active duplicate exists."""
        sub = self.get_submission(submission_id)
        if sub is None:
            return None, "not_found"
        if str(sub["status"]) == "pending":
            return None, "already_pending"
        conflict = self._connection.execute(
            """
            SELECT id FROM submissions
            WHERE telegram_id = ? AND route_id = ? AND id != ?
              AND (status = 'pending' OR (status = 'approved' AND COALESCE(is_zone, 0) = 0))
            LIMIT 1
            """,
            (int(sub["telegram_id"]), int(sub["route_id"]), submission_id),
        ).fetchone()
        if conflict is not None:
            return None, "conflict_active_submission"
        self._connection.execute(
            """
            UPDATE submissions
            SET status = 'pending', is_zone = 0, awarded_points = NULL,
                reviewed_at = NULL, reviewer_id = NULL, rejection_reason = NULL
            WHERE id = ?
            """,
            (submission_id,),
        )
        self._connection.commit()
        return self.get_submission(submission_id), None

    def record_admin_review_message(
        self, submission_id: int, chat_id: int, message_id: int, is_caption: bool
    ) -> None:
        self._connection.execute(
            """
            INSERT OR IGNORE INTO admin_review_messages
                (submission_id, chat_id, message_id, is_caption)
            VALUES (?, ?, ?, ?)
            """,
            (submission_id, chat_id, message_id, 1 if is_caption else 0),
        )
        self._connection.commit()

    def get_admin_review_messages(self, submission_id: int) -> list[sqlite3.Row]:
        return list(
            self._connection.execute(
                """
                SELECT chat_id, message_id, is_caption
                FROM admin_review_messages
                WHERE submission_id = ?
                """,
                (submission_id,),
            )
        )

    def delete_admin_review_messages(self, submission_id: int) -> None:
        self._connection.execute(
            "DELETE FROM admin_review_messages WHERE submission_id = ?", (submission_id,)
        )
        self._connection.commit()

    @staticmethod
    def _parse_utc(ts_str: str) -> dt.datetime:
        cleaned = ts_str.strip()
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                return dt.datetime.strptime(cleaned[:19], fmt).replace(
                    tzinfo=dt.timezone.utc
                )
            except ValueError:
                continue
        return dt.datetime.now(dt.timezone.utc)

    def get_setting(self, key: str, default: Optional[str] = None) -> Optional[str]:
        row = self._connection.execute(
            "SELECT value FROM league_settings WHERE key = ?", (key,)
        ).fetchone()
        return str(row["value"]) if row is not None else default

    def set_setting(self, key: str, value: str) -> None:
        self._connection.execute(
            """
            INSERT INTO league_settings (key, value)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, str(value)),
        )
        self._connection.commit()

    def get_league_start_at(self) -> str:
        return self.get_setting("league_start_at") or _utc_now_str()

    def set_league_start_at(self, ts_str: str) -> None:
        parsed = self._parse_utc(ts_str)
        self.set_setting("league_start_at", parsed.strftime("%Y-%m-%d %H:%M:%S"))

    def get_streak_base_points(self) -> int:
        raw = self.get_setting("streak_base_points", str(DEFAULT_STREAK_BASE_POINTS))
        try:
            return max(0, int(raw or DEFAULT_STREAK_BASE_POINTS))
        except ValueError:
            return DEFAULT_STREAK_BASE_POINTS

    def set_streak_base_points(self, points: int) -> None:
        if points < 0:
            raise ValueError("streak_base_points cannot be negative")
        self.set_setting("streak_base_points", str(int(points)))

    def get_duo_weekly_bonus_points(self) -> int:
        raw = self.get_setting(
            "duo_weekly_bonus_points", str(DEFAULT_DUO_WEEKLY_BONUS_POINTS)
        )
        try:
            return max(0, int(raw or DEFAULT_DUO_WEEKLY_BONUS_POINTS))
        except ValueError:
            return DEFAULT_DUO_WEEKLY_BONUS_POINTS

    def set_duo_weekly_bonus_points(self, points: int) -> None:
        if points < 0:
            raise ValueError("duo_weekly_bonus_points cannot be negative")
        self.set_setting("duo_weekly_bonus_points", str(int(points)))

    def get_holiday_climb_points(self) -> int:
        raw = self.get_setting(
            "holiday_climb_points", str(DEFAULT_HOLIDAY_CLIMB_POINTS)
        )
        try:
            return max(1, int(raw or DEFAULT_HOLIDAY_CLIMB_POINTS))
        except ValueError:
            return DEFAULT_HOLIDAY_CLIMB_POINTS

    def set_holiday_climb_points(self, points: int) -> None:
        if points <= 0:
            raise ValueError("holiday_climb_points must be positive")
        self.set_setting("holiday_climb_points", str(int(points)))

    def is_holiday_mode(self) -> bool:
        return self.get_setting("holiday_mode", "0") == "1"

    def set_holiday_mode(self, active: bool, *, now: Optional[str] = None) -> bool:
        """Activates or deactivates Holiday Mode and tracks pause intervals for 4-day periods."""
        current = self.is_holiday_mode()
        ts = now if now is not None else _utc_now_str()
        if active and not current:
            self._connection.execute(
                "INSERT INTO holiday_intervals (started_at) VALUES (?)", (ts,)
            )
            self.set_setting("holiday_mode", "1")
            return True
        if not active and current:
            self._connection.execute(
                "UPDATE holiday_intervals SET ended_at = ? WHERE ended_at IS NULL",
                (ts,),
            )
            self.set_setting("holiday_mode", "0")
            return True
        return False

    def get_effective_elapsed_seconds(self, ts_str: Optional[str] = None) -> float:
        """Returns active league seconds elapsed from league_start_at to ts_str, excluding holiday intervals."""
        start_dt = self._parse_utc(self.get_league_start_at())
        target_dt = self._parse_utc(ts_str if ts_str is not None else _utc_now_str())
        if target_dt <= start_dt:
            return 0.0
        total_seconds = (target_dt - start_dt).total_seconds()
        paused_seconds = 0.0
        intervals = self._connection.execute(
            "SELECT started_at, ended_at FROM holiday_intervals ORDER BY id"
        ).fetchall()
        for row in intervals:
            iv_start = max(start_dt, self._parse_utc(str(row["started_at"])))
            iv_end = (
                min(target_dt, self._parse_utc(str(row["ended_at"])))
                if row["ended_at"] is not None
                else target_dt
            )
            if iv_end > iv_start:
                paused_seconds += (iv_end - iv_start).total_seconds()
        return max(0.0, total_seconds - paused_seconds)

    def get_period_index(self, ts_str: Optional[str] = None) -> int:
        """Returns the 0-based 4-day period index for ts_str."""
        return int(self.get_effective_elapsed_seconds(ts_str) // FOUR_DAY_PERIOD_SECONDS)

    def get_week_index(self, ts_str: Optional[str] = None) -> int:
        """Returns the 0-based 7-day week index for ts_str."""
        return int(self.get_effective_elapsed_seconds(ts_str) // WEEK_PERIOD_SECONDS)

    def get_current_period_info(self, now: Optional[str] = None) -> dict[str, Any]:
        eff = self.get_effective_elapsed_seconds(now)
        p_idx = int(eff // FOUR_DAY_PERIOD_SECONDS)
        w_idx = int(eff // WEEK_PERIOD_SECONDS)
        into_period = int(eff % FOUR_DAY_PERIOD_SECONDS)
        return {
            "period_index": p_idx,
            "period_number": p_idx + 1,
            "week_index": w_idx,
            "week_number": w_idx + 1,
            "holiday_mode": self.is_holiday_mode(),
            "seconds_into_period": into_period,
            "seconds_remaining_in_period": FOUR_DAY_PERIOD_SECONDS - into_period,
            "league_start_at": self.get_league_start_at(),
        }

    @staticmethod
    def compute_period_volume_bonus(route_points_list: Sequence[int]) -> int:
        """Computes the end-of-4-day-period multi-route bonus:
        1 climb: 0; 2 climbs: 2% of sum; 3 climbs: 4% of sum; 4+: 5% of top 4 most valuable climbs.
        """
        vals = sorted((int(p) for p in route_points_list if int(p) > 0), reverse=True)
        count = len(vals)
        if count <= 1:
            return 0
        if count == 2:
            raw = 0.02 * sum(vals[:2])
        elif count == 3:
            raw = 0.04 * sum(vals[:3])
        else:
            raw = 0.05 * sum(vals[:4])
        return max(1, int(round(raw))) if raw > 0 else 0

    def _student_approved_route_climbs(
        self, telegram_id: int
    ) -> list[dict[str, int]]:
        """Returns approved route submissions for telegram_id with resolved period_index, week_index, and earned_points."""
        rows = self._connection.execute(
            """
            SELECT s.id, s.route_id, s.submitted_at, s.period_index, s.week_index,
                   COALESCE(s.is_zone, 0) AS is_zone,
                   CASE
                       WHEN COALESCE(s.is_zone, 0) = 1
                           THEN COALESCE(s.awarded_points, r.zone_points, 0)
                       ELSE r.points
                   END AS earned_points
            FROM submissions s
            JOIN routes r ON r.id = s.route_id
            WHERE s.telegram_id = ? AND s.status = 'approved'
            ORDER BY s.id
            """,
            (telegram_id,),
        ).fetchall()
        climbs: list[dict[str, int]] = []
        for r in rows:
            p_idx = (
                int(r["period_index"])
                if r["period_index"] is not None
                else self.get_period_index(str(r["submitted_at"]))
            )
            w_idx = (
                int(r["week_index"])
                if r["week_index"] is not None
                else self.get_week_index(str(r["submitted_at"]))
            )
            climbs.append(
                {
                    "route_id": int(r["route_id"]),
                    "period_index": p_idx,
                    "week_index": w_idx,
                    "earned_points": int(r["earned_points"]),
                    "is_top": 0 if int(r["is_zone"]) == 1 else 1,
                }
            )
        return climbs

    def compute_student_bonuses(
        self, telegram_id: int, *, now: Optional[str] = None
    ) -> dict[str, Any]:
        """Computes all bonus point components for a student:
        - 4-day period consistency counter & streak bonus
        - 4-day period multi-route volume bonuses (completed periods vs active period pending)
        - Weekly Duo bonus points
        - Holiday climb points
        - Admin point adjustments
        """
        cur_p_idx = self.get_period_index(now)
        cur_w_idx = self.get_week_index(now)
        climbs = self._student_approved_route_climbs(telegram_id)

        # Group best earned_points per (period_index, route_id)
        period_route_best: dict[int, dict[int, int]] = {}
        active_weeks: set[int] = set()
        for c in climbs:
            p_idx = c["period_index"]
            w_idx = c["week_index"]
            r_id = c["route_id"]
            pts = c["earned_points"]
            active_weeks.add(w_idx)
            by_route = period_route_best.setdefault(p_idx, {})
            if pts > by_route.get(r_id, 0):
                by_route[r_id] = pts

        # 1. 4-day period consistency streak counter:
        #Wait: let's check both active_periods and completed_periods!
        active_periods = sorted(period_route_best.keys())
        streak_counter = len(active_periods)
        streak_base = self.get_streak_base_points()
        streak_bonus = (streak_counter * (streak_counter + 1) // 2) * streak_base

        # 2. 4-day period multi-route volume bonus (awarded at the end of each 4-day period):
        completed_volume_bonus = 0
        period_volume_details: list[dict[str, int]] = []
        active_period_pending_volume_bonus = 0
        active_period_climbs_count = len(period_route_best.get(cur_p_idx, {}))
        for p_idx in active_periods:
            pts_list = list(period_route_best[p_idx].values())
            vol_b = self.compute_period_volume_bonus(pts_list)
            if p_idx < cur_p_idx:
                completed_volume_bonus += vol_b
                if vol_b > 0:
                    period_volume_details.append(
                        {
                            "period_index": p_idx,
                            "period_number": p_idx + 1,
                            "climbs": len(pts_list),
                            "bonus": vol_b,
                        }
                    )
            elif p_idx == cur_p_idx:
                active_period_pending_volume_bonus = vol_b

        # 3. Weekly Duo bonus:
        duo = self.get_student_duo(telegram_id)
        duo_weekly_rate = self.get_duo_weekly_bonus_points()
        duo_weeks_completed = 0
        duo_bonus_points = 0
        current_week_self_climbed = cur_w_idx in active_weeks
        current_week_partner_climbed = False
        if duo is not None and duo.is_full:
            partner_ids = [mid for mid in duo.member_ids if mid != telegram_id]
            if partner_ids:
                partner_id = partner_ids[0]
                partner_climbs = self._student_approved_route_climbs(partner_id)
                partner_weeks = {c["week_index"] for c in partner_climbs}
                current_week_partner_climbed = cur_w_idx in partner_weeks
                shared_weeks = active_weeks & partner_weeks
                duo_weeks_completed = len(shared_weeks)
                duo_bonus_points = duo_weeks_completed * duo_weekly_rate

        # 4. Holiday climb points (max once per climber):
        h_row = self._connection.execute(
            """
            SELECT COALESCE(SUM(awarded_points), 0) AS pts,
                   COUNT(*) AS cnt
            FROM holiday_submissions
            WHERE telegram_id = ? AND status = 'approved'
            """,
            (telegram_id,),
        ).fetchone()
        holiday_points = int(h_row["pts"] or 0) if h_row else 0
        holiday_completed = (int(h_row["cnt"] or 0) > 0) if h_row else False

        # 5. Admin point adjustments:
        adj_row = self._connection.execute(
            """
            SELECT COALESCE(SUM(delta), 0) AS total_delta
            FROM point_adjustments
            WHERE telegram_id = ?
            """,
            (telegram_id,),
        ).fetchone()
        adjustment_points = int(adj_row["total_delta"] or 0) if adj_row else 0

        return {
            "streak_counter": streak_counter,
            "streak_base_points": streak_base,
            "streak_bonus_points": streak_bonus,
            "next_streak_reward": (streak_counter + 1) * streak_base,
            "current_period_index": cur_p_idx,
            "current_period_climbed": cur_p_idx in period_route_best,
            "active_period_climbs_count": active_period_climbs_count,
            "active_period_pending_volume_bonus": active_period_pending_volume_bonus,
            "volume_bonus_points": completed_volume_bonus,
            "period_volume_details": period_volume_details,
            "duo_id": duo.id if duo else None,
            "duo_name": duo.name if duo else None,
            "duo_weeks_completed": duo_weeks_completed,
            "duo_bonus_points": duo_bonus_points,
            "current_week_self_climbed": current_week_self_climbed,
            "current_week_partner_climbed": current_week_partner_climbed,
            "holiday_points": holiday_points,
            "holiday_completed": holiday_completed,
            "adjustment_points": adjustment_points,
            "total_bonus_points": (
                streak_bonus
                + completed_volume_bonus
                + duo_bonus_points
                + holiday_points
                + adjustment_points
            ),
        }

    def leaderboard_detailed(
        self, *, now: Optional[str] = None
    ) -> list[dict[str, Any]]:
        base_rows = list(
            self._connection.execute(
                """
                SELECT st.telegram_id,
                       st.full_name,
                       COALESCE(st.username, st.full_name) AS username,
                       COALESCE(route_scores.points, 0) AS route_points,
                       COALESCE(chal_scores.points, 0) AS challenge_points,
                       COALESCE(route_scores.tops, 0) AS tops,
                       COALESCE(route_scores.zones, 0) AS zones,
                       COALESCE(chal_scores.challenges, 0) AS challenges
                FROM students st
                LEFT JOIN (
                    SELECT best.telegram_id,
                           SUM(best.earned_points) AS points,
                           SUM(best.is_top) AS tops,
                           SUM(best.is_zone_only) AS zones
                    FROM (
                        SELECT s.telegram_id,
                               s.route_id,
                               MAX(
                                   CASE
                                       WHEN COALESCE(s.is_zone, 0) = 1
                                           THEN COALESCE(s.awarded_points, r.zone_points, 0)
                                       ELSE r.points
                                   END
                               ) AS earned_points,
                               MAX(CASE WHEN COALESCE(s.is_zone, 0) = 0 THEN 1 ELSE 0 END) AS is_top,
                               CASE
                                   WHEN MAX(CASE WHEN COALESCE(s.is_zone, 0) = 0 THEN 1 ELSE 0 END) = 0
                                    AND MAX(CASE WHEN COALESCE(s.is_zone, 0) = 1 THEN 1 ELSE 0 END) = 1
                                   THEN 1 ELSE 0
                               END AS is_zone_only
                        FROM submissions s
                        JOIN routes r ON r.id = s.route_id
                        WHERE s.status = 'approved'
                        GROUP BY s.telegram_id, s.route_id
                    ) best
                    GROUP BY best.telegram_id
                ) route_scores ON route_scores.telegram_id = st.telegram_id
                LEFT JOIN (
                    SELECT cbest.telegram_id,
                           SUM(cbest.points) AS points,
                           COUNT(*) AS challenges
                    FROM (
                        SELECT cs.telegram_id,
                               cs.challenge_id,
                               c.points AS points
                        FROM challenge_submissions cs
                        JOIN challenges c ON c.id = cs.challenge_id
                        WHERE cs.status = 'approved'
                        GROUP BY cs.telegram_id, cs.challenge_id
                    ) cbest
                    GROUP BY cbest.telegram_id
                ) chal_scores ON chal_scores.telegram_id = st.telegram_id
                """
            )
        )
        enriched: list[dict[str, Any]] = []
        for row in base_rows:
            tid = int(row["telegram_id"])
            bonuses = self.compute_student_bonuses(tid, now=now)
            route_pts = int(row["route_points"])
            chal_pts = int(row["challenge_points"])
            total_pts = route_pts + chal_pts + int(bonuses["total_bonus_points"])
            enriched.append(
                {
                    "telegram_id": tid,
                    "full_name": str(row["full_name"]),
                    "username": str(row["username"]),
                    "points": total_pts,
                    "route_points": route_pts,
                    "challenge_points": chal_pts,
                    "tops": int(row["tops"]),
                    "zones": int(row["zones"]),
                    "challenges": int(row["challenges"]),
                    "streak_counter": int(bonuses["streak_counter"]),
                    "streak_bonus": int(bonuses["streak_bonus_points"]),
                    "volume_bonus": int(bonuses["volume_bonus_points"]),
                    "duo_bonus": int(bonuses["duo_bonus_points"]),
                    "holiday_points": int(bonuses["holiday_points"]),
                    "adjustment_points": int(bonuses["adjustment_points"]),
                }
            )
        enriched.sort(
            key=lambda item: (
                -int(item["points"]),
                -int(item["tops"]),
                -int(item["challenges"]),
                -int(item["zones"]),
                str(item["username"]).lower(),
            )
        )
        return enriched

    def leaderboard(self) -> list[tuple[str, int]]:
        return [
            (str(row["username"]), int(row["points"]))
            for row in self.leaderboard_detailed()
        ]

    def get_student_profile(
        self, telegram_id: int, *, now: Optional[str] = None
    ) -> Optional[dict[str, Any]]:
        student = self.get_student(telegram_id)
        if student is None:
            return None

        rankings = _compute_competition_ranks(self.leaderboard_detailed(now=now))
        rank, points, tops, zones, challenges_done = 1, 0, 0, 0, 0
        for comp_rank, row in rankings:
            if int(row["telegram_id"]) == telegram_id:
                rank = comp_rank
                points = int(row["points"])
                tops = int(row["tops"])
                zones = int(row["zones"])
                challenges_done = int(row["challenges"])
                break

        bonuses = self.compute_student_bonuses(telegram_id, now=now)
        duo = self.get_student_duo(telegram_id)
        adjustments = self.list_point_adjustments(telegram_id)

        approved_rows = self._connection.execute(
            """
            SELECT r.id, r.name, r.points, MAX(s.reviewed_at) AS reviewed_at
            FROM submissions s
            JOIN routes r ON r.id = s.route_id
            WHERE s.telegram_id = ? AND s.status = 'approved' AND COALESCE(s.is_zone, 0) = 0
            GROUP BY r.id
            ORDER BY r.id
            """,
            (telegram_id,),
        ).fetchall()

        zone_rows = self._connection.execute(
            """
            SELECT r.id, r.name, r.points AS route_points,
                   MAX(COALESCE(s.awarded_points, r.zone_points, 0)) AS points,
                   MAX(s.reviewed_at) AS reviewed_at
            FROM submissions s
            JOIN routes r ON r.id = s.route_id
            WHERE s.telegram_id = ? AND s.status = 'approved' AND COALESCE(s.is_zone, 0) = 1
              AND NOT EXISTS (
                  SELECT 1 FROM submissions s2
                  WHERE s2.telegram_id = s.telegram_id AND s2.route_id = s.route_id
                    AND s2.status = 'approved' AND COALESCE(s2.is_zone, 0) = 0
              )
            GROUP BY r.id
            ORDER BY r.id
            """,
            (telegram_id,),
        ).fetchall()

        pending_rows = self._connection.execute(
            """
            SELECT s.id AS submission_id, r.id AS route_id, r.name, r.points, s.submitted_at
            FROM submissions s
            JOIN routes r ON r.id = s.route_id
            WHERE s.telegram_id = ? AND s.status = 'pending'
            ORDER BY s.submitted_at
            """,
            (telegram_id,),
        ).fetchall()

        approved_challenge_rows = self._connection.execute(
            """
            SELECT c.id, c.name, c.points, MAX(cs.reviewed_at) AS reviewed_at
            FROM challenge_submissions cs
            JOIN challenges c ON c.id = cs.challenge_id
            WHERE cs.telegram_id = ? AND cs.status = 'approved'
            GROUP BY c.id
            ORDER BY c.id
            """,
            (telegram_id,),
        ).fetchall()

        pending_challenge_rows = self._connection.execute(
            """
            SELECT cs.id AS submission_id, c.id AS challenge_id, c.name, c.points, cs.submitted_at
            FROM challenge_submissions cs
            JOIN challenges c ON c.id = cs.challenge_id
            WHERE cs.telegram_id = ? AND cs.status = 'pending'
            ORDER BY cs.submitted_at
            """,
            (telegram_id,),
        ).fetchall()

        pending_holiday_row = self._connection.execute(
            """
            SELECT id AS submission_id, media_type, submitted_at
            FROM holiday_submissions
            WHERE telegram_id = ? AND status = 'pending'
            LIMIT 1
            """,
            (telegram_id,),
        ).fetchone()

        raw_username = student["username"]
        raw_level = student["level"]
        raw_arkose = student["arkose_link"]
        return {
            "telegram_id": int(student["telegram_id"]),
            "full_name": str(student["full_name"]),
            "username": str(raw_username) if raw_username is not None else None,
            "display_name": str(student["display_name"]),
            "email": str(student["email"]),
            "level": str(raw_level) if raw_level is not None else None,
            "arkose_link": str(raw_arkose) if raw_arkose is not None else None,
            "pub_full_name": bool(student["pub_full_name"]),
            "pub_email": bool(student["pub_email"]),
            "pub_level": bool(student["pub_level"]),
            "pub_arkose": bool(student["pub_arkose"]),
            "pub_history": bool(student["pub_history"]),
            "registered_at": str(student["registered_at"]),
            "rank": rank,
            "total_students": len(rankings),
            "points": points,
            "tops": tops,
            "zones": zones,
            "challenges": challenges_done,
            "bonuses": bonuses,
            "duo": duo,
            "point_adjustments": [dict(a) for a in adjustments],
            "approved_routes": [dict(r) for r in approved_rows],
            "zone_routes": [dict(r) for r in zone_rows],
            "pending_routes": [dict(r) for r in pending_rows],
            "approved_challenges": [dict(r) for r in approved_challenge_rows],
            "pending_challenges": [dict(r) for r in pending_challenge_rows],
            "pending_holiday": dict(pending_holiday_row) if pending_holiday_row else None,
        }

    def get_export_rows(self) -> list[dict[str, Any]]:
        """Returns ranked student standings with username, full_name, email, route and challenge summaries for CSV export."""
        rankings = _compute_competition_ranks(self.leaderboard_detailed())
        results: list[dict[str, Any]] = []
        for comp_rank, row in rankings:
            tid = int(row["telegram_id"])
            student = self.get_student(tid)
            profile_data = self.get_student_profile(tid)
            completed = list(profile_data["approved_routes"]) if profile_data else []
            zone_list = list(profile_data["zone_routes"]) if profile_data else []
            chal_list = list(profile_data["approved_challenges"]) if profile_data else []
            route_summaries = [f"#{r['id']} {r['name']}" for r in completed] + [
                f"#{r['id']} {r['name']} (Zone: {r['points']} pts)" for r in zone_list
            ]
            chal_summaries = [f"#{c['id']} {c['name']} ({c['points']} pts)" for c in chal_list]
            results.append(
                {
                    "rank": comp_rank,
                    "telegram_id": tid,
                    "username": str(row["username"]),
                    "full_name": str(row["full_name"]),
                    "email": str(student["email"]) if student else "",
                    "points": int(row["points"]),
                    "tops": int(row["tops"]),
                    "zones": int(row["zones"]),
                    "challenges": int(row["challenges"]),
                    "completed_routes": "; ".join(route_summaries),
                    "completed_challenges": "; ".join(chal_summaries),
                }
            )
        return results

    # ------------------------------------------------------------------
    # Routesetter role management
    # ------------------------------------------------------------------

    def is_routesetter(self, telegram_id: int) -> bool:
        return (
            self._connection.execute(
                "SELECT 1 FROM routesetters WHERE telegram_id = ?", (telegram_id,)
            ).fetchone()
            is not None
        )

    def add_routesetter(
        self, telegram_id: int, added_by: Optional[int] = None
    ) -> bool:
        cursor = self._connection.execute(
            """
            INSERT OR IGNORE INTO routesetters (telegram_id, added_by)
            VALUES (?, ?)
            """,
            (telegram_id, added_by),
        )
        self._connection.commit()
        return cursor.rowcount > 0

    def remove_routesetter(self, telegram_id: int) -> bool:
        cursor = self._connection.execute(
            "DELETE FROM routesetters WHERE telegram_id = ?", (telegram_id,)
        )
        self._connection.commit()
        return cursor.rowcount > 0

    def list_routesetters(self) -> list[sqlite3.Row]:
        return list(
            self._connection.execute(
                """
                SELECT rs.telegram_id, rs.added_by, rs.added_at,
                       st.full_name, st.username, st.email
                FROM routesetters rs
                LEFT JOIN students st ON st.telegram_id = rs.telegram_id
                ORDER BY rs.added_at, rs.telegram_id
                """
            )
        )

    # ------------------------------------------------------------------
    # Challenges CRUD, photos, submissions & review
    # ------------------------------------------------------------------

    def add_challenge(
        self,
        name: str,
        points: int,
        description: Optional[str] = None,
        photos: Optional[Sequence[tuple[str, str] | str]] = None,
    ) -> int:
        cleaned_name = _sanitize_single_line(name)
        if not cleaned_name:
            raise ValueError("challenge name cannot be empty")
        if points <= 0:
            raise ValueError("points must be positive")
        cleaned_desc = description.strip() if description and description.strip() else None

        validated_photos: list[tuple[str, str]] = []
        for item in photos or ():
            media_type, file_id = ("photo", item) if isinstance(item, str) else item
            if media_type not in {"photo", "document"}:
                raise ValueError("invalid photo media_type")
            if not file_id or not file_id.strip():
                raise ValueError("photo file_id cannot be empty")
            validated_photos.append((media_type, file_id.strip()))

        cursor = self._connection.execute(
            "INSERT INTO challenges (name, description, points) VALUES (?, ?, ?)",
            (cleaned_name, cleaned_desc, int(points)),
        )
        challenge_id = int(cursor.lastrowid)
        if validated_photos:
            self._connection.executemany(
                "INSERT INTO challenge_photos (challenge_id, file_id, media_type) VALUES (?, ?, ?)",
                [(challenge_id, fid, mtype) for mtype, fid in validated_photos],
            )
        self._connection.commit()
        return challenge_id

    def update_challenge(
        self,
        challenge_id: int,
        *,
        name: Optional[str] = None,
        description: Any = _UNSET,
        points: Optional[int] = None,
        active: Optional[bool] = None,
    ) -> Optional[Challenge]:
        challenge = self.get_challenge(challenge_id)
        if challenge is None:
            return None

        new_name = challenge.name if name is None else _sanitize_single_line(name)
        if not new_name:
            raise ValueError("challenge name cannot be empty")

        new_points = challenge.points if points is None else int(points)
        if new_points <= 0:
            raise ValueError("points must be positive")

        if description is _UNSET:
            new_desc = challenge.description
        elif description is None:
            new_desc = None
        else:
            stripped = str(description).strip()
            new_desc = stripped if stripped else None

        new_active = challenge.active if active is None else bool(active)

        self._connection.execute(
            """
            UPDATE challenges
            SET name = ?, description = ?, points = ?, active = ?
            WHERE id = ?
            """,
            (new_name, new_desc, new_points, 1 if new_active else 0, challenge_id),
        )
        self._connection.commit()
        return self.get_challenge(challenge_id)

    def delete_challenge(self, challenge_id: int) -> Optional[Challenge]:
        """Permanently deletes a challenge (and cascades photos & submissions), returning the deleted Challenge."""
        existing = self.get_challenge(challenge_id)
        if existing is None:
            return None
        self._connection.execute("DELETE FROM challenges WHERE id = ?", (challenge_id,))
        self._connection.commit()
        return existing

    def set_challenge_active(self, challenge_id: int, active: bool) -> bool:
        return self.update_challenge(challenge_id, active=active) is not None

    def add_challenge_photo(
        self, challenge_id: int, file_id: str, media_type: str = "photo"
    ) -> int:
        if self.get_challenge(challenge_id) is None:
            raise ValueError("challenge not found")
        if media_type not in {"photo", "document"}:
            raise ValueError("invalid photo media_type")
        if not file_id or not file_id.strip():
            raise ValueError("photo file_id cannot be empty")
        cursor = self._connection.execute(
            "INSERT INTO challenge_photos (challenge_id, file_id, media_type) VALUES (?, ?, ?)",
            (challenge_id, file_id.strip(), media_type),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    def clear_challenge_photos(self, challenge_id: int) -> int:
        cursor = self._connection.execute(
            "DELETE FROM challenge_photos WHERE challenge_id = ?", (challenge_id,)
        )
        self._connection.commit()
        return int(cursor.rowcount)

    def get_challenge_photos(self, challenge_id: int) -> list[sqlite3.Row]:
        return list(
            self._connection.execute(
                """
                SELECT id, challenge_id, file_id, media_type, added_at
                FROM challenge_photos
                WHERE challenge_id = ?
                ORDER BY id
                """,
                (challenge_id,),
            )
        )

    def list_challenges(self, active_only: bool = True) -> list[Challenge]:
        where_clause = " WHERE c.active = 1" if active_only else ""
        query = f"{_CHALLENGE_SELECT}{where_clause} GROUP BY c.id ORDER BY c.id"
        return [_row_to_challenge(row) for row in self._connection.execute(query)]

    def get_challenge(self, challenge_id: int) -> Optional[Challenge]:
        row = self._connection.execute(
            f"{_CHALLENGE_SELECT} WHERE c.id = ? GROUP BY c.id", (challenge_id,)
        ).fetchone()
        return _row_to_challenge(row) if row is not None else None

    def get_challenge_details(
        self, challenge_id: int, telegram_id: Optional[int] = None
    ) -> Optional[dict[str, Any]]:
        challenge = self.get_challenge(challenge_id)
        if challenge is None:
            return None
        photos = self.get_challenge_photos(challenge_id)
        counts_row = self._connection.execute(
            """
            SELECT
                COUNT(DISTINCT CASE WHEN status = 'approved' THEN telegram_id END) AS completions_count,
                SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending_count
            FROM challenge_submissions
            WHERE challenge_id = ?
            """,
            (challenge_id,),
        ).fetchone()
        return {
            "challenge": challenge,
            "photos": [dict(p) for p in photos],
            "completions_count": int(counts_row["completions_count"] or 0) if counts_row else 0,
            "pending_count": int(counts_row["pending_count"] or 0) if counts_row else 0,
            "user_status": (
                self.get_student_challenge_status(telegram_id, challenge_id)
                if telegram_id is not None
                else None
            ),
        }

    def get_student_challenge_status(
        self, telegram_id: int, challenge_id: int
    ) -> Optional[str]:
        row = self._connection.execute(
            """
            SELECT status
            FROM challenge_submissions
            WHERE telegram_id = ? AND challenge_id = ? AND status IN ('approved', 'pending')
            ORDER BY CASE WHEN status = 'approved' THEN 1 ELSE 2 END
            LIMIT 1
            """,
            (telegram_id, challenge_id),
        ).fetchone()
        return str(row["status"]) if row is not None else None

    def get_student_challenge_statuses(self, telegram_id: int) -> dict[int, str]:
        rows = self._connection.execute(
            """
            SELECT challenge_id, status
            FROM challenge_submissions
            WHERE telegram_id = ? AND status IN ('approved', 'pending')
            ORDER BY CASE WHEN status = 'pending' THEN 1 ELSE 2 END
            """,
            (telegram_id,),
        ).fetchall()
        return {int(row["challenge_id"]): str(row["status"]) for row in rows}

    def create_challenge_submission(
        self,
        telegram_id: int,
        challenge_id: int,
        proof_file_id: Optional[str] = None,
        media_type: str = "video",
    ) -> int:
        if self.is_holiday_mode():
            raise ValueError("holiday_mode_active")
        challenge = self.get_challenge(challenge_id)
        if challenge is None or not challenge.active:
            raise ValueError("challenge is not active")
        existing = self.get_student_challenge_status(telegram_id, challenge_id)
        if existing == "approved":
            raise ValueError("already_approved")
        if existing == "pending":
            raise ValueError("already_pending")
        if media_type == "none":
            stored_file_id = ""
        else:
            if media_type not in {"video", "video_note", "document", "animation", "photo"}:
                raise ValueError("invalid media_type")
            if not proof_file_id or not proof_file_id.strip():
                raise ValueError("proof_file_id cannot be empty")
            stored_file_id = proof_file_id
        cursor = self._connection.execute(
            """
            INSERT INTO challenge_submissions (telegram_id, challenge_id, video_file_id, media_type)
            VALUES (?, ?, ?, ?)
            """,
            (telegram_id, challenge_id, stored_file_id, media_type),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    def withdraw_pending_challenge_submission(
        self, telegram_id: int, challenge_id: int
    ) -> Optional[dict[str, Any]]:
        row = self._connection.execute(
            """
            SELECT cs.id, cs.challenge_id, c.name AS challenge_name, cs.telegram_id
            FROM challenge_submissions cs
            JOIN challenges c ON c.id = cs.challenge_id
            WHERE cs.telegram_id = ? AND cs.challenge_id = ? AND cs.status = 'pending'
            """,
            (telegram_id, challenge_id),
        ).fetchone()
        if row is None:
            return None
        submission_id = int(row["id"])
        admin_msgs = self.get_admin_challenge_review_messages(submission_id)
        self._connection.execute(
            "DELETE FROM challenge_submissions WHERE id = ? AND status = 'pending'",
            (submission_id,),
        )
        self._connection.commit()
        return {
            "id": submission_id,
            "challenge_id": int(row["challenge_id"]),
            "challenge_name": str(row["challenge_name"]),
            "telegram_id": int(row["telegram_id"]),
            "admin_messages": admin_msgs,
        }

    def get_challenge_submission(self, submission_id: int) -> Optional[sqlite3.Row]:
        return self._connection.execute(
            f"{_CHALLENGE_SUBMISSION_SELECT} WHERE cs.id = ?",
            (submission_id,),
        ).fetchone()

    def pending_challenge_submissions(self) -> list[sqlite3.Row]:
        return list(
            self._connection.execute(
                f"{_CHALLENGE_SUBMISSION_SELECT} WHERE cs.status = 'pending' "
                "ORDER BY cs.submitted_at, cs.id"
            )
        )

    def all_challenge_submissions(
        self, status_filter: Optional[str] = None
    ) -> list[sqlite3.Row]:
        flt = (status_filter or "all").strip().lower()
        where_map = {
            "pending": " WHERE cs.status = 'pending'",
            "approved": " WHERE cs.status = 'approved'",
            "rejected": " WHERE cs.status = 'rejected'",
            "all": "",
        }
        if flt not in where_map:
            raise ValueError("invalid status filter")
        return list(
            self._connection.execute(
                f"{_CHALLENGE_SUBMISSION_SELECT}{where_map[flt]} ORDER BY cs.id DESC"
            )
        )

    def review_challenge_submission(
        self,
        submission_id: int,
        status: str,
        reviewer_id: Optional[int] = None,
        rejection_reason: Optional[str] = None,
    ) -> Optional[sqlite3.Row]:
        if status not in {"approved", "rejected"}:
            raise ValueError("invalid review status")
        sub = self.get_challenge_submission(submission_id)
        if sub is None or str(sub["status"]) != "pending":
            return None
        reason = rejection_reason.strip() if rejection_reason else None
        if status == "approved":
            conflict = self._connection.execute(
                """
                SELECT id FROM challenge_submissions
                WHERE telegram_id = ? AND challenge_id = ? AND id != ?
                  AND status = 'approved'
                LIMIT 1
                """,
                (int(sub["telegram_id"]), int(sub["challenge_id"]), submission_id),
            ).fetchone()
            if conflict is not None:
                return None
        cursor = self._connection.execute(
            """
            UPDATE challenge_submissions
            SET status = ?, reviewed_at = CURRENT_TIMESTAMP,
                reviewer_id = ?, rejection_reason = ?
            WHERE id = ? AND status = 'pending'
            """,
            (status, reviewer_id, reason, submission_id),
        )
        self._connection.commit()
        return self.get_challenge_submission(submission_id) if cursor.rowcount > 0 else None

    def reopen_challenge_submission(
        self, submission_id: int
    ) -> tuple[Optional[sqlite3.Row], Optional[str]]:
        sub = self.get_challenge_submission(submission_id)
        if sub is None:
            return None, "not_found"
        if str(sub["status"]) == "pending":
            return None, "already_pending"
        conflict = self._connection.execute(
            """
            SELECT id FROM challenge_submissions
            WHERE telegram_id = ? AND challenge_id = ? AND id != ?
              AND status IN ('pending', 'approved')
            LIMIT 1
            """,
            (int(sub["telegram_id"]), int(sub["challenge_id"]), submission_id),
        ).fetchone()
        if conflict is not None:
            return None, "conflict_active_submission"
        self._connection.execute(
            """
            UPDATE challenge_submissions
            SET status = 'pending', reviewed_at = NULL, reviewer_id = NULL, rejection_reason = NULL
            WHERE id = ?
            """,
            (submission_id,),
        )
        self._connection.commit()
        return self.get_challenge_submission(submission_id), None

    def record_admin_challenge_review_message(
        self, submission_id: int, chat_id: int, message_id: int, is_caption: bool
    ) -> None:
        self._connection.execute(
            """
            INSERT OR IGNORE INTO admin_challenge_review_messages
                (submission_id, chat_id, message_id, is_caption)
            VALUES (?, ?, ?, ?)
            """,
            (submission_id, chat_id, message_id, 1 if is_caption else 0),
        )
        self._connection.commit()

    def get_admin_challenge_review_messages(self, submission_id: int) -> list[sqlite3.Row]:
        return list(
            self._connection.execute(
                """
                SELECT chat_id, message_id, is_caption
                FROM admin_challenge_review_messages
                WHERE submission_id = ?
                """,
                (submission_id,),
            )
        )

    def delete_admin_challenge_review_messages(self, submission_id: int) -> None:
        self._connection.execute(
            "DELETE FROM admin_challenge_review_messages WHERE submission_id = ?",
            (submission_id,),
        )
        self._connection.commit()

    # ------------------------------------------------------------------
    # Audit logs
    # ------------------------------------------------------------------

    def add_audit_log(
        self,
        actor_id: int,
        actor_name: str,
        actor_role: str,
        action: str,
        *,
        target_type: Optional[str] = None,
        target_id: Optional[int] = None,
        details: Optional[str] = None,
    ) -> int:
        role = actor_role if actor_role in {"unregistered", "climber", "routesetter", "admin"} else "unregistered"
        cleaned_name = _sanitize_single_line(actor_name) or str(actor_id)
        cleaned_action = _sanitize_single_line(action) or "unknown"
        cleaned_details = _sanitize_single_line(details) if details else None
        cursor = self._connection.execute(
            """
            INSERT INTO audit_logs
                (actor_id, actor_name, actor_role, action, target_type, target_id, details)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(actor_id),
                cleaned_name,
                role,
                cleaned_action,
                target_type,
                int(target_id) if target_id is not None else None,
                cleaned_details,
            ),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    def _audit_where(
        self, role_filter: Optional[str] = None, actor_id: Optional[int] = None
    ) -> tuple[str, list[Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if role_filter and role_filter != "all":
            if role_filter not in {"unregistered", "climber", "routesetter", "admin"}:
                raise ValueError("invalid role filter")
            clauses.append("actor_role = ?")
            params.append(role_filter)
        if actor_id is not None:
            clauses.append("actor_id = ?")
            params.append(int(actor_id))
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        return where, params

    def count_audit_logs(
        self, role_filter: Optional[str] = None, actor_id: Optional[int] = None
    ) -> int:
        where, params = self._audit_where(role_filter=role_filter, actor_id=actor_id)
        row = self._connection.execute(
            f"SELECT COUNT(*) AS cnt FROM audit_logs{where}", params
        ).fetchone()
        return int(row["cnt"]) if row else 0

    def list_audit_logs(
        self,
        role_filter: Optional[str] = None,
        actor_id: Optional[int] = None,
        *,
        limit: int = 10,
        offset: int = 0,
    ) -> list[sqlite3.Row]:
        where, params = self._audit_where(role_filter=role_filter, actor_id=actor_id)
        params.extend([max(1, int(limit)), max(0, int(offset))])
        return list(
            self._connection.execute(
                f"""
                SELECT id, created_at, actor_id, actor_name, actor_role,
                       action, target_type, target_id, details
                FROM audit_logs{where}
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                params,
            )
        )

    def get_all_audit_logs(
        self, role_filter: Optional[str] = None, actor_id: Optional[int] = None
    ) -> list[sqlite3.Row]:
        where, params = self._audit_where(role_filter=role_filter, actor_id=actor_id)
        return list(
            self._connection.execute(
                f"""
                SELECT id, created_at, actor_id, actor_name, actor_role,
                       action, target_type, target_id, details
                FROM audit_logs{where}
                ORDER BY id DESC
                """,
                params,
            )
        )

    # ------------------------------------------------------------------
    # Duos CRUD, join requests, leaving & weekly bonus details
    # ------------------------------------------------------------------

    def _build_duo(self, duo_row: sqlite3.Row) -> Duo:
        duo_id = int(duo_row["id"])
        members = self._connection.execute(
            """
            SELECT dm.telegram_id,
                   st.full_name,
                   st.username,
                   COALESCE(st.username, st.full_name) AS display_name
            FROM duo_members dm
            JOIN students st ON st.telegram_id = dm.telegram_id
            WHERE dm.duo_id = ?
            ORDER BY dm.joined_at, dm.telegram_id
            """,
            (duo_id,),
        ).fetchall()
        return Duo(
            id=duo_id,
            name=str(duo_row["name"]),
            creator_id=int(duo_row["creator_id"]),
            created_at=str(duo_row["created_at"]),
            member_ids=tuple(int(m["telegram_id"]) for m in members),
            member_names=tuple(str(m["display_name"]) for m in members),
        )

    def create_duo(
        self, creator_id: int, name: str, *, created_at: Optional[str] = None
    ) -> int:
        if not self.is_registered(creator_id):
            raise ValueError("not_registered")
        if self.get_student_duo(creator_id) is not None:
            raise ValueError("already_in_duo")
        cleaned_name = _sanitize_single_line(name)
        if not cleaned_name:
            raise ValueError("duo name cannot be empty")
        ts = created_at if created_at is not None else _utc_now_str()
        cursor = self._connection.execute(
            "INSERT INTO duos (name, creator_id, created_at) VALUES (?, ?, ?)",
            (cleaned_name, creator_id, ts),
        )
        duo_id = int(cursor.lastrowid)
        self._connection.execute(
            "INSERT INTO duo_members (duo_id, telegram_id, joined_at) VALUES (?, ?, ?)",
            (duo_id, creator_id, ts),
        )
        # Cancel any pending join requests made by creator_id to other duos
        self._connection.execute(
            """
            UPDATE duo_join_requests
            SET status = 'rejected', reviewed_at = CURRENT_TIMESTAMP
            WHERE requester_id = ? AND status = 'pending'
            """,
            (creator_id,),
        )
        self._connection.commit()
        return duo_id

    def get_duo(self, duo_id: int) -> Optional[Duo]:
        row = self._connection.execute(
            "SELECT id, name, creator_id, created_at FROM duos WHERE id = ?",
            (duo_id,),
        ).fetchone()
        return self._build_duo(row) if row is not None else None

    def list_duos(self) -> list[Duo]:
        rows = self._connection.execute(
            "SELECT id, name, creator_id, created_at FROM duos ORDER BY id"
        ).fetchall()
        return [self._build_duo(r) for r in rows]

    def get_student_duo(self, telegram_id: int) -> Optional[Duo]:
        row = self._connection.execute(
            "SELECT duo_id FROM duo_members WHERE telegram_id = ?",
            (telegram_id,),
        ).fetchone()
        if row is None:
            return None
        return self.get_duo(int(row["duo_id"]))

    def get_duo_details(
        self,
        duo_id: int,
        viewer_id: Optional[int] = None,
        *,
        now: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        duo = self.get_duo(duo_id)
        if duo is None:
            return None
        cur_w_idx = self.get_week_index(now)
        member_rows = self._connection.execute(
            """
            SELECT dm.telegram_id, dm.joined_at,
                   st.full_name, st.username,
                   COALESCE(st.username, st.full_name) AS display_name
            FROM duo_members dm
            JOIN students st ON st.telegram_id = dm.telegram_id
            WHERE dm.duo_id = ?
            ORDER BY dm.joined_at, dm.telegram_id
            """,
            (duo_id,),
        ).fetchall()
        members_info: list[dict[str, Any]] = []
        member_weeks: list[set[int]] = []
        for m in member_rows:
            mid = int(m["telegram_id"])
            climbs = self._student_approved_route_climbs(mid)
            weeks = {c["week_index"] for c in climbs}
            member_weeks.append(weeks)
            members_info.append(
                {
                    "telegram_id": mid,
                    "full_name": str(m["full_name"]),
                    "username": str(m["username"]) if m["username"] else None,
                    "display_name": str(m["display_name"]),
                    "is_creator": mid == duo.creator_id,
                    "climbed_this_week": cur_w_idx in weeks,
                }
            )
        if len(member_weeks) >= 2:
            shared_weeks = member_weeks[0] & member_weeks[1]
            weekly_bonus_count = len(shared_weeks)
            current_week_both = cur_w_idx in shared_weeks
        else:
            weekly_bonus_count = 0
            current_week_both = False
        weekly_rate = self.get_duo_weekly_bonus_points()
        pending_reqs = self.list_duo_join_requests(duo_id, status="pending")
        viewer_pending = any(
            int(r["requester_id"]) == viewer_id for r in pending_reqs
        ) if viewer_id is not None else False
        return {
            "duo": duo,
            "members": members_info,
            "is_full": duo.is_full,
            "weekly_bonus_rate": weekly_rate,
            "weekly_bonus_count": weekly_bonus_count,
            "weekly_bonus_points_each": weekly_bonus_count * weekly_rate,
            "current_week_both_climbed": current_week_both,
            "pending_requests": [dict(r) for r in pending_reqs],
            "viewer_has_pending_request": viewer_pending,
            "viewer_is_member": (viewer_id in duo.member_ids) if viewer_id is not None else False,
            "viewer_is_creator": (viewer_id == duo.creator_id) if viewer_id is not None else False,
        }

    def create_duo_join_request(self, duo_id: int, requester_id: int) -> int:
        if not self.is_registered(requester_id):
            raise ValueError("not_registered")
        if self.get_student_duo(requester_id) is not None:
            raise ValueError("already_in_duo")
        duo = self.get_duo(duo_id)
        if duo is None:
            raise ValueError("duo_not_found")
        if duo.is_full:
            raise ValueError("duo_full")
        existing = self._connection.execute(
            """
            SELECT id FROM duo_join_requests
            WHERE duo_id = ? AND requester_id = ? AND status = 'pending'
            LIMIT 1
            """,
            (duo_id, requester_id),
        ).fetchone()
        if existing is not None:
            raise ValueError("already_pending")
        cursor = self._connection.execute(
            """
            INSERT INTO duo_join_requests (duo_id, requester_id)
            VALUES (?, ?)
            """,
            (duo_id, requester_id),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    def get_duo_join_request(self, request_id: int) -> Optional[sqlite3.Row]:
        return self._connection.execute(
            """
            SELECT djr.id, djr.duo_id, d.name AS duo_name, d.creator_id,
                   djr.requester_id,
                   st.full_name AS requester_full_name,
                   st.username AS requester_username,
                   COALESCE(st.username, st.full_name) AS requester_display_name,
                   djr.status, djr.requested_at, djr.reviewed_at
            FROM duo_join_requests djr
            JOIN duos d ON d.id = djr.duo_id
            JOIN students st ON st.telegram_id = djr.requester_id
            WHERE djr.id = ?
            """,
            (request_id,),
        ).fetchone()

    def list_duo_join_requests(
        self, duo_id: int, status: str = "pending"
    ) -> list[sqlite3.Row]:
        query = """
            SELECT djr.id, djr.duo_id, d.name AS duo_name, d.creator_id,
                   djr.requester_id,
                   st.full_name AS requester_full_name,
                   st.username AS requester_username,
                   COALESCE(st.username, st.full_name) AS requester_display_name,
                   djr.status, djr.requested_at, djr.reviewed_at
            FROM duo_join_requests djr
            JOIN duos d ON d.id = djr.duo_id
            JOIN students st ON st.telegram_id = djr.requester_id
            WHERE djr.duo_id = ?
        """
        params: list[Any] = [duo_id]
        if status and status != "all":
            query += " AND djr.status = ?"
            params.append(status)
        query += " ORDER BY djr.id"
        return list(self._connection.execute(query, params))

    def review_duo_join_request(
        self, request_id: int, reviewer_id: int, status: str
    ) -> tuple[Optional[sqlite3.Row], Optional[str]]:
        if status not in {"approved", "rejected"}:
            raise ValueError("invalid review status")
        req = self.get_duo_join_request(request_id)
        if req is None or str(req["status"]) != "pending":
            return None, "not_pending"
        duo = self.get_duo(int(req["duo_id"]))
        if duo is None:
            return None, "duo_not_found"
        if int(reviewer_id) != duo.creator_id:
            return None, "not_creator"
        requester_id = int(req["requester_id"])

        if status == "approved":
            if duo.is_full:
                return None, "duo_full"
            if self.get_student_duo(requester_id) is not None:
                return None, "requester_already_in_duo"
            self._connection.execute(
                """
                UPDATE duo_join_requests
                SET status = 'approved', reviewed_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = 'pending'
                """,
                (request_id,),
            )
            self._connection.execute(
                "INSERT INTO duo_members (duo_id, telegram_id) VALUES (?, ?)",
                (duo.id, requester_id),
            )
            # Reject other pending requests for this duo (now full) and other requests by requester_id
            self._connection.execute(
                """
                UPDATE duo_join_requests
                SET status = 'rejected', reviewed_at = CURRENT_TIMESTAMP
                WHERE status = 'pending' AND (duo_id = ? OR requester_id = ?)
                """,
                (duo.id, requester_id),
            )
        else:
            self._connection.execute(
                """
                UPDATE duo_join_requests
                SET status = 'rejected', reviewed_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = 'pending'
                """,
                (request_id,),
            )
        self._connection.commit()
        return self.get_duo_join_request(request_id), None

    def leave_duo(self, telegram_id: int) -> Optional[dict[str, Any]]:
        """Removes telegram_id from their current duo.
        If they were the sole member, automatically deletes the duo.
        If 1 member remains and the leaving member was creator, transfers creator_id to the remaining member.
        """
        duo = self.get_student_duo(telegram_id)
        if duo is None:
            return None
        self._connection.execute(
            "DELETE FROM duo_members WHERE duo_id = ? AND telegram_id = ?",
            (duo.id, telegram_id),
        )
        remaining = [mid for mid in duo.member_ids if mid != telegram_id]
        if not remaining:
            self._connection.execute("DELETE FROM duos WHERE id = ?", (duo.id,))
            self._connection.commit()
            return {
                "duo": duo,
                "deleted_duo": True,
                "remaining_member_id": None,
            }
        rem_id = remaining[0]
        if duo.creator_id == telegram_id:
            self._connection.execute(
                "UPDATE duos SET creator_id = ? WHERE id = ?",
                (rem_id, duo.id),
            )
        self._connection.commit()
        return {
            "duo": duo,
            "deleted_duo": False,
            "remaining_member_id": rem_id,
        }

    # ------------------------------------------------------------------
    # Admin Point Adjustments
    # ------------------------------------------------------------------

    def add_point_adjustment(
        self,
        telegram_id: int,
        delta: int,
        reason: Optional[str] = None,
        admin_id: Optional[int] = None,
    ) -> int:
        if not self.is_registered(telegram_id):
            raise ValueError("student is not registered")
        if int(delta) == 0:
            raise ValueError("delta cannot be zero")
        cleaned_reason = _sanitize_single_line(reason) if reason and reason.strip() else None
        cursor = self._connection.execute(
            """
            INSERT INTO point_adjustments (telegram_id, delta, reason, admin_id)
            VALUES (?, ?, ?, ?)
            """,
            (telegram_id, int(delta), cleaned_reason, admin_id),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    def list_point_adjustments(
        self, telegram_id: Optional[int] = None
    ) -> list[sqlite3.Row]:
        if telegram_id is not None:
            return list(
                self._connection.execute(
                    """
                    SELECT id, telegram_id, delta, reason, admin_id, created_at
                    FROM point_adjustments
                    WHERE telegram_id = ?
                    ORDER BY id DESC
                    """,
                    (telegram_id,),
                )
            )
        return list(
            self._connection.execute(
                """
                SELECT pa.id, pa.telegram_id, st.full_name,
                       COALESCE(st.username, st.full_name) AS username,
                       pa.delta, pa.reason, pa.admin_id, pa.created_at
                FROM point_adjustments pa
                JOIN students st ON st.telegram_id = pa.telegram_id
                ORDER BY pa.id DESC
                """
            )
        )

    # ------------------------------------------------------------------
    # Holiday Mode Submissions & Review
    # ------------------------------------------------------------------

    def get_student_holiday_status(self, telegram_id: int) -> Optional[str]:
        row = self._connection.execute(
            """
            SELECT status
            FROM holiday_submissions
            WHERE telegram_id = ? AND status IN ('approved', 'pending')
            ORDER BY CASE WHEN status = 'approved' THEN 1 ELSE 2 END
            LIMIT 1
            """,
            (telegram_id,),
        ).fetchone()
        return str(row["status"]) if row is not None else None

    def create_holiday_submission(
        self,
        telegram_id: int,
        file_id: str,
        media_type: str = "video",
    ) -> int:
        if not self.is_holiday_mode():
            raise ValueError("holiday_mode_inactive")
        if not self.is_registered(telegram_id):
            raise ValueError("not_registered")
        existing = self.get_student_holiday_status(telegram_id)
        if existing == "approved":
            raise ValueError("already_approved")
        if existing == "pending":
            raise ValueError("already_pending")
        if media_type not in {"video", "video_note", "document", "animation", "photo"}:
            raise ValueError("invalid media_type")
        if not file_id or not file_id.strip():
            raise ValueError("file_id cannot be empty")
        cursor = self._connection.execute(
            """
            INSERT INTO holiday_submissions (telegram_id, file_id, media_type)
            VALUES (?, ?, ?)
            """,
            (telegram_id, file_id.strip(), media_type),
        )
        self._connection.commit()
        return int(cursor.lastrowid)

    def withdraw_pending_holiday_submission(
        self, telegram_id: int
    ) -> Optional[dict[str, Any]]:
        row = self._connection.execute(
            """
            SELECT id, telegram_id
            FROM holiday_submissions
            WHERE telegram_id = ? AND status = 'pending'
            """,
            (telegram_id,),
        ).fetchone()
        if row is None:
            return None
        sub_id = int(row["id"])
        admin_msgs = self.get_admin_holiday_review_messages(sub_id)
        self._connection.execute(
            "DELETE FROM holiday_submissions WHERE id = ? AND status = 'pending'",
            (sub_id,),
        )
        self._connection.commit()
        return {
            "id": sub_id,
            "telegram_id": int(row["telegram_id"]),
            "admin_messages": admin_msgs,
        }

    def get_holiday_submission(self, submission_id: int) -> Optional[sqlite3.Row]:
        return self._connection.execute(
            f"{_HOLIDAY_SUBMISSION_SELECT} WHERE hs.id = ?",
            (submission_id,),
        ).fetchone()

    def pending_holiday_submissions(self) -> list[sqlite3.Row]:
        return list(
            self._connection.execute(
                f"{_HOLIDAY_SUBMISSION_SELECT} WHERE hs.status = 'pending' "
                "ORDER BY hs.submitted_at, hs.id"
            )
        )

    def all_holiday_submissions(
        self, status_filter: Optional[str] = None
    ) -> list[sqlite3.Row]:
        flt = (status_filter or "all").strip().lower()
        where_map = {
            "pending": " WHERE hs.status = 'pending'",
            "approved": " WHERE hs.status = 'approved'",
            "rejected": " WHERE hs.status = 'rejected'",
            "all": "",
        }
        if flt not in where_map:
            raise ValueError("invalid status filter")
        return list(
            self._connection.execute(
                f"{_HOLIDAY_SUBMISSION_SELECT}{where_map[flt]} ORDER BY hs.id DESC"
            )
        )

    def review_holiday_submission(
        self,
        submission_id: int,
        status: str,
        reviewer_id: Optional[int] = None,
        rejection_reason: Optional[str] = None,
    ) -> Optional[sqlite3.Row]:
        if status not in {"approved", "rejected"}:
            raise ValueError("invalid review status")
        sub = self.get_holiday_submission(submission_id)
        if sub is None or str(sub["status"]) != "pending":
            return None
        reason = rejection_reason.strip() if rejection_reason else None
        pts: Optional[int] = None
        if status == "approved":
            conflict = self._connection.execute(
                """
                SELECT id FROM holiday_submissions
                WHERE telegram_id = ? AND id != ? AND status = 'approved'
                LIMIT 1
                """,
                (int(sub["telegram_id"]), submission_id),
            ).fetchone()
            if conflict is not None:
                return None
            pts = self.get_holiday_climb_points()
        cursor = self._connection.execute(
            """
            UPDATE holiday_submissions
            SET status = ?, awarded_points = ?, reviewed_at = CURRENT_TIMESTAMP,
                reviewer_id = ?, rejection_reason = ?
            WHERE id = ? AND status = 'pending'
            """,
            (status, pts, reviewer_id, reason, submission_id),
        )
        self._connection.commit()
        return self.get_holiday_submission(submission_id) if cursor.rowcount > 0 else None

    def record_admin_holiday_review_message(
        self, submission_id: int, chat_id: int, message_id: int, is_caption: bool
    ) -> None:
        self._connection.execute(
            """
            INSERT OR IGNORE INTO admin_holiday_review_messages
                (submission_id, chat_id, message_id, is_caption)
            VALUES (?, ?, ?, ?)
            """,
            (submission_id, chat_id, message_id, 1 if is_caption else 0),
        )
        self._connection.commit()

    def get_admin_holiday_review_messages(self, submission_id: int) -> list[sqlite3.Row]:
        return list(
            self._connection.execute(
                """
                SELECT chat_id, message_id, is_caption
                FROM admin_holiday_review_messages
                WHERE submission_id = ?
                """,
                (submission_id,),
            )
        )

    def delete_admin_holiday_review_messages(self, submission_id: int) -> None:
        self._connection.execute(
            "DELETE FROM admin_holiday_review_messages WHERE submission_id = ?",
            (submission_id,),
        )
        self._connection.commit()
