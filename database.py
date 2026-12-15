"""
Database schema and async helper functions supporting both SQLite and PostgreSQL.
Uses aiosqlite for local storage and asyncpg for PostgreSQL cloud database.
All data is partitioned by Discord guild_id (per-server isolation).
"""

import os
import re
import logging
from contextlib import asynccontextmanager
import aiosqlite
import asyncpg
from datetime import datetime, timezone

log = logging.getLogger("claims-bot")

DATABASE_URL = os.environ.get("DATABASE_URL")
IS_POSTGRES = DATABASE_URL is not None and (DATABASE_URL.startswith("postgres://") or DATABASE_URL.startswith("postgresql://"))
DB_PATH = "claims.db"

DEFAULT_CONFIG = {
    "banner_creation_cost": "37",
    "staff_role_id": "0",
    "weekly_reset_day": "0",
    "weekly_blocks": "7",
    "distribution_day": "0",
    "distribution_hour": "0",
    "last_distribution": "",
    "max_queue_chunks": "1",
    "reserve_mode": "topup",
    "weekly_reserve_blocks": "2",
}


def _format_query(query: str) -> str:
    """Helper to transform SQLite query syntax to PostgreSQL syntax if needed."""
    if not IS_POSTGRES:
        return query
    
    # 1. Replace ? with $1, $2, $3...
    count = [0]
    def repl(m):
        count[0] += 1
        return f"${count[0]}"
    q = re.sub(r'\?', repl, query)
    
    # 2. Replace INSERT OR IGNORE with INSERT ... ON CONFLICT DO NOTHING
    q = re.sub(r'(?i)\bINSERT OR IGNORE\b', 'INSERT', q)
    if 'ON CONFLICT' not in q and 'INSERT' in q.upper():
        if 'INSERT OR IGNORE' in query.upper():
            q += " ON CONFLICT DO NOTHING"
            
    # 3. Strip COLLATE NOCASE (Postgres will use case-insensitive schema comparison or LOWER)
    q = q.replace("COLLATE NOCASE", "")
    
    return q


# ── Connection Pool ───────────────────────────────────────────────────
_pool = None
_pool_lock = None  # Initialised lazily inside async context
leader_lease = None  # Set only by the failover supervisor, before loading cogs.


async def _get_pool():
    global _pool, _pool_lock
    # Initialise the lock lazily (needs a running event loop)
    if _pool_lock is None:
        import asyncio
        _pool_lock = asyncio.Lock()
    async with _pool_lock:
        if _pool is None:
            _pool = await asyncpg.create_pool(
                DATABASE_URL, min_size=1, max_size=5, timeout=10,
                command_timeout=10, statement_cache_size=0,
            )
    return _pool


class DBConnection:
    def __init__(self):
        self.sqlite_conn = None
        self.pg_conn = None
        self._pg_pool = None  # Remember which pool we acquired from
        self._in_transaction = False

    async def __aenter__(self):
        if IS_POSTGRES:
            self._pg_pool = await _get_pool()
            self.pg_conn = await self._pg_pool.acquire(timeout=10)
            return self
        else:
            self.sqlite_conn = await aiosqlite.connect(DB_PATH)
            self.sqlite_conn.row_factory = aiosqlite.Row
            return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self.pg_conn and self._pg_pool:
            await self._pg_pool.release(self.pg_conn)
        if self.sqlite_conn:
            await self.sqlite_conn.close()

    async def execute(self, query: str, params: tuple = ()):
        q = _format_query(query)
        if IS_POSTGRES:
            async with self._fenced():
                await self.pg_conn.execute(q, *params)
        else:
            await self.sqlite_conn.execute(q, params)
            if not self._in_transaction:
                await self.sqlite_conn.commit()

    async def fetchone(self, query: str, params: tuple = ()) -> dict | None:
        q = _format_query(query)
        if IS_POSTGRES:
            async with self._fenced():
                row = await self.pg_conn.fetchrow(q, *params)
            return dict(row) if row else None
        else:
            async with self.sqlite_conn.execute(q, params) as cur:
                row = await cur.fetchone()
                return dict(row) if row else None

    async def fetchall(self, query: str, params: tuple = ()) -> list[dict]:
        q = _format_query(query)
        if IS_POSTGRES:
            async with self._fenced():
                rows = await self.pg_conn.fetch(q, *params)
            return [dict(r) for r in rows]
        else:
            async with self.sqlite_conn.execute(q, params) as cur:
                rows = await cur.fetchall()
                return [dict(r) for r in rows]

    async def execute_returning_one(self, query: str, params: tuple = ()) -> dict | None:
        """Run a single-row mutation with RETURNING and commit it on both backends."""
        row = await self.fetchone(query, params)
        if not IS_POSTGRES and not self._in_transaction:
            await self.sqlite_conn.commit()
        return row

    @asynccontextmanager
    async def transaction(self):
        """One atomic, leader-fenced unit; no query commits before the unit ends."""
        if self._in_transaction:
            raise RuntimeError("Nested application transactions are not supported.")
        if IS_POSTGRES:
            async with self._fenced(), self.pg_conn.transaction():
                self._in_transaction = True
                try:
                    yield self
                finally:
                    self._in_transaction = False
        else:
            await self.sqlite_conn.execute("PRAGMA foreign_keys = ON")
            await self.sqlite_conn.execute("BEGIN IMMEDIATE")
            self._in_transaction = True
            try:
                yield self
                await self.sqlite_conn.commit()
            except BaseException:
                await self.sqlite_conn.rollback()
                raise
            finally:
                self._in_transaction = False

    @asynccontextmanager
    async def _fenced(self):
        if self._in_transaction or leader_lease is None:
            yield
        else:
            async with leader_lease.fence(self.pg_conn):
                yield


def war_schema(postgres: bool) -> str:
    prefix = "sunset_war." if postgres else ""
    tables = f"""
        CREATE TABLE IF NOT EXISTS {prefix}war_stock (
            guild_id BIGINT NOT NULL,
            location_key TEXT NOT NULL,
            location TEXT NOT NULL,
            hay INTEGER NOT NULL CHECK (hay >= 0),
            diamonds INTEGER NOT NULL CHECK (diamonds >= 0),
            iron INTEGER NOT NULL DEFAULT 0 CHECK (iron >= 0),
            arrows INTEGER NOT NULL DEFAULT 0 CHECK (arrows >= 0),
            logs INTEGER NOT NULL DEFAULT 0 CHECK (logs >= 0),
            PRIMARY KEY (guild_id, location_key)
        );
        CREATE TABLE IF NOT EXISTS {prefix}war_settings (
            guild_id BIGINT NOT NULL,
            key TEXT NOT NULL,
            value TEXT NOT NULL,
            PRIMARY KEY (guild_id, key)
        );
    """
    if not postgres:
        return tables
    # The bot connects as the owner. Neither table needs a public Data API policy.
    return ("CREATE SCHEMA IF NOT EXISTS sunset_war; "
            "REVOKE ALL ON SCHEMA sunset_war FROM PUBLIC; " + tables +
            "ALTER TABLE sunset_war.war_stock "
            "ADD COLUMN IF NOT EXISTS iron INTEGER NOT NULL DEFAULT 0 CHECK (iron >= 0), "
            "ADD COLUMN IF NOT EXISTS arrows INTEGER NOT NULL DEFAULT 0 CHECK (arrows >= 0), "
            "ADD COLUMN IF NOT EXISTS logs INTEGER NOT NULL DEFAULT 0 CHECK (logs >= 0); "
            "ALTER TABLE sunset_war.war_stock ENABLE ROW LEVEL SECURITY; "
            "ALTER TABLE sunset_war.war_settings ENABLE ROW LEVEL SECURITY;")


async def init_db():
    """Create all tables if they don't exist and run schema migrations. Called on startup."""
    from acclimation_store import schema as acclimation_schema, migrate_sqlite_quest_types
    from handbook_store import schema as handbook_schema
    from bank_store import schema as bank_schema
    from banner_store import schema as banner_schema
    from library_store import schema as library_schema
    if IS_POSTGRES:
        conn = await asyncpg.connect(
            DATABASE_URL, timeout=10, command_timeout=10, statement_cache_size=0,
        )
        try:
            # ── Create tables (only runs if they don't exist yet) ──
            await conn.execute(
                """
                CREATE TABLE IF NOT EXISTS lands (
                    id            SERIAL PRIMARY KEY,
                    guild_id      BIGINT  NOT NULL DEFAULT 0,
                    name          TEXT    NOT NULL,
                    owner_id      BIGINT  NOT NULL,
                    chunks        INTEGER NOT NULL DEFAULT 0,
                    bonus_members INTEGER NOT NULL DEFAULT 0,
                    created_at    TEXT    NOT NULL
                );

                CREATE TABLE IF NOT EXISTS members (
                    id       SERIAL PRIMARY KEY,
                    land_id  INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    user_id  BIGINT  NOT NULL,
                    UNIQUE(land_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS claim_requests (
                    id               SERIAL PRIMARY KEY,
                    land_id          INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    chunks_requested INTEGER NOT NULL DEFAULT 1,
                    purpose          TEXT    NOT NULL DEFAULT 'other',
                    requested_at     TEXT    NOT NULL,
                    status           TEXT    NOT NULL DEFAULT 'pending'
                );

                CREATE TABLE IF NOT EXISTS purchases (
                    id            SERIAL PRIMARY KEY,
                    land_id       INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    type          TEXT    NOT NULL,
                    price_paid    INTEGER NOT NULL DEFAULT 0,
                    purchased_at  TEXT    NOT NULL
                );

                CREATE TABLE IF NOT EXISTS config (
                    guild_id BIGINT NOT NULL,
                    key      TEXT   NOT NULL,
                    value    TEXT   NOT NULL,
                    PRIMARY KEY (guild_id, key)
                );

                CREATE TABLE IF NOT EXISTS reserve (
                    guild_id        BIGINT PRIMARY KEY,
                    total_blocks    INTEGER NOT NULL DEFAULT 0,
                    protected_min   INTEGER NOT NULL DEFAULT 3,
                    leftover_blocks INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS auctions (
                    id             SERIAL PRIMARY KEY,
                    guild_id       BIGINT  NOT NULL,
                    status         TEXT    NOT NULL DEFAULT 'active',
                    blocks_offered INTEGER NOT NULL DEFAULT 0,
                    started_at     TEXT    NOT NULL,
                    ends_at        TEXT    NOT NULL
                );

                CREATE TABLE IF NOT EXISTS auction_bids (
                    id          SERIAL PRIMARY KEY,
                    auction_id  INTEGER NOT NULL REFERENCES auctions(id) ON DELETE CASCADE,
                    land_id     INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    bid_amount  INTEGER NOT NULL,
                    bid_at      TEXT    NOT NULL,
                    UNIQUE(auction_id, land_id)
                );

                CREATE TABLE IF NOT EXISTS rotation_order (
                    id         SERIAL PRIMARY KEY,
                    guild_id   BIGINT  NOT NULL,
                    land_id    INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    position   INTEGER NOT NULL,
                    UNIQUE(guild_id, land_id)
                );

                CREATE TABLE IF NOT EXISTS rotation_offers (
                    id          SERIAL PRIMARY KEY,
                    guild_id    BIGINT  NOT NULL,
                    land_id     INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    message_id  BIGINT,
                    status      TEXT    NOT NULL DEFAULT 'pending',
                    offered_at  TEXT    NOT NULL,
                    resolved_at TEXT
                );

                CREATE TABLE IF NOT EXISTS officers (
                    id       SERIAL PRIMARY KEY,
                    land_id  INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    user_id  BIGINT  NOT NULL,
                    UNIQUE(land_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS block_ledger (
                    id          SERIAL PRIMARY KEY,
                    land_id     INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    guild_id    BIGINT  NOT NULL,
                    type        TEXT    NOT NULL,
                    blocks      INTEGER NOT NULL DEFAULT 1,
                    note        TEXT,
                    recorded_by BIGINT,
                    created_at  TEXT    NOT NULL
                );
                """
            )

            # ── Migrations for existing databases ──
            await conn.execute(war_schema(True))
            await conn.execute(acclimation_schema(True))
            await conn.execute(handbook_schema(True))
            await conn.execute(bank_schema(True))
            await conn.execute(banner_schema(True))
            await conn.execute(library_schema(True))
            await conn.execute("ALTER TABLE claim_requests ADD COLUMN IF NOT EXISTS approved_at TEXT, "
                               "ADD COLUMN IF NOT EXISTS offer_notified_at TEXT, "
                               "ADD COLUMN IF NOT EXISTS original_blocks INTEGER")
            migrations = [
                "ALTER TABLE lands ADD COLUMN IF NOT EXISTS guild_id BIGINT DEFAULT 0",
                "ALTER TABLE lands ADD COLUMN IF NOT EXISTS bonus_members INTEGER DEFAULT 0",
                "ALTER TABLE lands DROP CONSTRAINT IF EXISTS lands_name_key",
                "ALTER TABLE lands DROP CONSTRAINT IF EXISTS lands_owner_id_key",
                "ALTER TABLE reserve ADD COLUMN IF NOT EXISTS leftover_blocks INTEGER DEFAULT 0",
            ]
            for sql in migrations:
                try:
                    await conn.execute(sql)
                except Exception as e:
                    log.warning(f"Migration skipped: {e}")
        finally:
            await conn.close()
        await _get_pool()
    else:
        async with aiosqlite.connect(DB_PATH) as db:
            await db.executescript(
                """
                CREATE TABLE IF NOT EXISTS lands (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id      INTEGER NOT NULL DEFAULT 0,
                    name          TEXT    NOT NULL COLLATE NOCASE,
                    owner_id      INTEGER NOT NULL,
                    chunks        INTEGER NOT NULL DEFAULT 0,
                    bonus_members INTEGER NOT NULL DEFAULT 0,
                    created_at    TEXT    NOT NULL
                );

                CREATE TABLE IF NOT EXISTS members (
                    id       INTEGER PRIMARY KEY AUTOINCREMENT,
                    land_id  INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    user_id  INTEGER NOT NULL,
                    UNIQUE(land_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS claim_requests (
                    id               INTEGER PRIMARY KEY AUTOINCREMENT,
                    land_id          INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    chunks_requested INTEGER NOT NULL DEFAULT 1,
                    purpose          TEXT    NOT NULL DEFAULT 'other',
                    requested_at     TEXT    NOT NULL,
                    status           TEXT    NOT NULL DEFAULT 'pending'
                );

                CREATE TABLE IF NOT EXISTS purchases (
                    id            INTEGER PRIMARY KEY AUTOINCREMENT,
                    land_id       INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    type          TEXT    NOT NULL,
                    price_paid    INTEGER NOT NULL DEFAULT 0,
                    purchased_at  TEXT    NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reserve (
                    guild_id       INTEGER PRIMARY KEY,
                    total_blocks   INTEGER NOT NULL DEFAULT 0,
                    protected_min  INTEGER NOT NULL DEFAULT 3,
                    leftover_blocks INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS config (
                    guild_id INTEGER NOT NULL,
                    key      TEXT    NOT NULL,
                    value    TEXT    NOT NULL,
                    PRIMARY KEY (guild_id, key)
                );

                CREATE TABLE IF NOT EXISTS auctions (
                    id             INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id       INTEGER NOT NULL,
                    status         TEXT    NOT NULL DEFAULT 'active',
                    blocks_offered INTEGER NOT NULL DEFAULT 0,
                    started_at     TEXT    NOT NULL,
                    ends_at        TEXT    NOT NULL
                );

                CREATE TABLE IF NOT EXISTS auction_bids (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    auction_id  INTEGER NOT NULL REFERENCES auctions(id) ON DELETE CASCADE,
                    land_id     INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    bid_amount  INTEGER NOT NULL,
                    bid_at      TEXT    NOT NULL,
                    UNIQUE(auction_id, land_id)
                );

                CREATE TABLE IF NOT EXISTS rotation_order (
                    id         INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id   INTEGER NOT NULL,
                    land_id    INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    position   INTEGER NOT NULL,
                    UNIQUE(guild_id, land_id)
                );

                CREATE TABLE IF NOT EXISTS rotation_offers (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    guild_id    INTEGER NOT NULL,
                    land_id     INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    message_id  INTEGER,
                    status      TEXT    NOT NULL DEFAULT 'pending',
                    offered_at  TEXT    NOT NULL,
                    resolved_at TEXT
                );

                CREATE TABLE IF NOT EXISTS officers (
                    id       INTEGER PRIMARY KEY AUTOINCREMENT,
                    land_id  INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    user_id  INTEGER NOT NULL,
                    UNIQUE(land_id, user_id)
                );

                CREATE TABLE IF NOT EXISTS block_ledger (
                    id          INTEGER PRIMARY KEY AUTOINCREMENT,
                    land_id     INTEGER NOT NULL REFERENCES lands(id) ON DELETE CASCADE,
                    guild_id    INTEGER NOT NULL,
                    type        TEXT    NOT NULL,
                    blocks      INTEGER NOT NULL DEFAULT 1,
                    note        TEXT,
                    recorded_by INTEGER,
                    created_at  TEXT    NOT NULL
                );
                """
            )
            # Soft migrations
            await db.executescript(war_schema(False))
            await migrate_sqlite_quest_types(db)
            await db.executescript(acclimation_schema(False))
            await db.executescript(handbook_schema(False))
            await db.executescript(bank_schema(False))
            await db.executescript(banner_schema(False))
            await db.executescript(library_schema(False))
            async with db.execute("PRAGMA table_info(claim_requests)") as cursor:
                claim_columns = {row[1] for row in await cursor.fetchall()}
            for column in ("approved_at", "offer_notified_at"):
                if column not in claim_columns:
                    await db.execute(f"ALTER TABLE claim_requests ADD COLUMN {column} TEXT")
            if "original_blocks" not in claim_columns:
                await db.execute("ALTER TABLE claim_requests ADD COLUMN original_blocks INTEGER")
            async with db.execute("PRAGMA table_info(war_stock)") as cursor:
                existing = {row[1] for row in await cursor.fetchall()}
            for column in ("iron", "arrows", "logs"):
                if column not in existing:
                    await db.execute(f"ALTER TABLE war_stock ADD COLUMN {column} INTEGER "
                                     f"NOT NULL DEFAULT 0 CHECK ({column} >= 0)")
            for migration in [
                "ALTER TABLE lands ADD COLUMN guild_id INTEGER DEFAULT 0",
                "ALTER TABLE lands ADD COLUMN bonus_members INTEGER DEFAULT 0",
                "ALTER TABLE reserve ADD COLUMN leftover_blocks INTEGER DEFAULT 0",
            ]:
                try:
                    await db.execute(migration)
                except Exception:
                    pass
            await db.commit()


# ── Config helpers ────────────────────────────────────────────────────

async def get_config(guild_id: int, key: str) -> str:
    if key == "full_block_cost":
        key = "banner_creation_cost"
    async with DBConnection() as conn:
        row = await conn.fetchone(
            "SELECT value FROM config WHERE guild_id = ? AND key = ?",
            (guild_id, key),
        )
        if row:
            return row["value"]
        return DEFAULT_CONFIG.get(key, "")


async def set_config(guild_id: int, key: str, value: str):
    if key == "full_block_cost":
        key = "banner_creation_cost"
    async with DBConnection() as conn:
        if IS_POSTGRES:
            await conn.execute(
                "INSERT INTO config (guild_id, key, value) VALUES (?, ?, ?) "
                "ON CONFLICT (guild_id, key) DO UPDATE SET value = EXCLUDED.value",
                (guild_id, key, value),
            )
        else:
            await conn.execute(
                "INSERT INTO config (guild_id, key, value) VALUES (?, ?, ?) "
                "ON CONFLICT(guild_id, key) DO UPDATE SET value = excluded.value",
                (guild_id, key, value),
            )


async def get_full_block_cost(guild_id: int) -> int:
    from banner_store import unit_cost
    async with DBConnection() as conn:
        return await unit_cost(conn, guild_id)


async def get_staff_role_id(guild_id: int) -> int:
    val = await get_config(guild_id, "staff_role_id")
    return int(val) if val else 0


# ── Land helpers ──────────────────────────────────────────────────────

async def create_land(guild_id: int, name: str, owner_id: int, chunks: int = 0) -> int:
    return (await register_land(guild_id, name, owner_id, chunks))["id"]


async def register_land(guild_id, name, owner, chunks):
    """Serialize names and owners with other settlement and bank changes in this guild."""
    import bank_store as bank
    name = name.strip()
    if not name or not 0 <= chunks <= 2_147_483_647:
        raise ValueError("Provide a settlement name and a valid nonnegative chunk count.")
    async with bank.write(guild_id) as conn:
        if await conn.fetchone("SELECT 1 FROM lands WHERE guild_id=? AND LOWER(name)=LOWER(?)", (guild_id, name)):
            raise ValueError("A settlement with that name already exists here.")
        if await conn.fetchone("SELECT 1 FROM lands WHERE guild_id=? AND owner_id=?", (guild_id, owner)):
            raise ValueError("That player already owns a settlement here.")
        return await conn.execute_returning_one(
            "INSERT INTO lands (guild_id,name,owner_id,chunks,created_at) VALUES (?,?,?,?,?) RETURNING *",
            (guild_id, name, owner, chunks, bank.now().isoformat()))


async def revise_land(guild, actor, previous, field, target, *, staff):
    """Compare the confirmed values under lock. Never overwrite another editor's changes."""
    import bank_store as bank
    if field not in ("chunks", "bonus_members", "owner_id") or type(target) is not int:
        raise ValueError("Invalid settlement change.")
    transfer = field == "owner_id"
    if not transfer and not 0 <= target <= 2_147_483_647:
        raise ValueError("The new count must be between 0 and 2,147,483,647.")
    async with bank.write(guild) as conn:
        lock = " FOR UPDATE" if IS_POSTGRES else ""
        key = (guild, previous["id"])
        land = await conn.fetchone("SELECT * FROM lands WHERE guild_id=? AND id=?" + lock, key)
        if not land or previous["guild_id"] != guild:
            raise ValueError("This settlement is no longer registered here.")
        if not staff and not (transfer and land["owner_id"] == actor):
            raise ValueError("You no longer have permission for this change.")
        if any(land[k] != previous[k] for k in ("name", "owner_id", field)):
            raise ValueError("This settlement changed. Reopen its settings before trying again.")
        if land[field] == target:
            raise ValueError("That value is already in effect.")
        if transfer:
            if await conn.fetchone("SELECT 1 FROM lands WHERE guild_id=? AND owner_id=?", (guild, target)):
                raise ValueError("That player already owns a settlement here.")
            await conn.execute("DELETE FROM officers WHERE land_id=? AND user_id=?", (land["id"], target))
            await conn.execute("DELETE FROM members WHERE land_id=? AND user_id=?", (land["id"], target))
            await conn.execute("UPDATE claim_requests SET offer_notified_at=NULL WHERE land_id=? AND status='approved'",
                               (land["id"],))
        return await conn.execute_returning_one(
            f"UPDATE lands SET {field}=? WHERE guild_id=? AND id=? RETURNING *", (target,) + key)


async def get_land_by_owner(guild_id: int, owner_id: int) -> dict | None:
    async with DBConnection() as conn:
        return await conn.fetchone(
            "SELECT * FROM lands WHERE guild_id = ? AND owner_id = ?",
            (guild_id, owner_id),
        )


async def get_land_by_name(guild_id: int, name: str) -> dict | None:
    async with DBConnection() as conn:
        return await conn.fetchone(
            "SELECT * FROM lands WHERE guild_id = ? AND LOWER(name) = LOWER(?)",
            (guild_id, name),
        )


async def get_land_by_id(land_id: int) -> dict | None:
    async with DBConnection() as conn:
        return await conn.fetchone("SELECT * FROM lands WHERE id = ?", (land_id,))


async def ledger_land_names(guild, actor, text, *, staff):
    pattern = text.strip().replace("!", "!!").replace("%", "!%").replace("_", "!_")
    query = "SELECT l.name FROM lands l WHERE l.guild_id=? AND LOWER(l.name) LIKE LOWER(?) ESCAPE '!'"
    params = (guild, f"%{pattern}%")
    if not staff:
        query += " AND (l.owner_id=? OR EXISTS (SELECT 1 FROM officers o WHERE o.land_id=l.id AND o.user_id=?))"
        params += (actor, actor)
    async with DBConnection() as conn:
        return await conn.fetchall(query+" ORDER BY LOWER(l.name),l.id LIMIT 25", params)


async def update_land_chunks(land_id: int, new_chunks: int):
    async with DBConnection() as conn:
        await conn.execute("UPDATE lands SET chunks = ? WHERE id = ?", (new_chunks, land_id))


async def add_land_chunks(land_id: int, amount: int):
    """Apply an allocation to the current count, including after a long-lived offer."""
    async with DBConnection() as conn:
        row = await conn.execute_returning_one(
            "UPDATE lands SET chunks=CASE WHEN chunks+? < 0 THEN 0 ELSE chunks+? END WHERE id=? RETURNING chunks",
            (amount, amount, land_id))
        if not row:
            raise ValueError("The land no longer exists.")
        return row["chunks"]


async def update_land_owner(land_id: int, new_owner_id: int):
    async with DBConnection() as conn:
        await conn.execute("UPDATE lands SET owner_id = ? WHERE id = ?", (new_owner_id, land_id))
        await conn.execute("DELETE FROM officers WHERE land_id = ? AND user_id = ?", (land_id, new_owner_id))


async def get_land_for_user(guild_id: int, user_id: int, *, include_officers=False) -> dict | None:
    """Prefer ownership, then membership. A profile can also include historical officer-only records."""
    land = await get_land_by_owner(guild_id, user_id)
    if land:
        return land
    async with DBConnection() as conn:
        member_land = await conn.fetchone(
            "SELECT l.* FROM lands l JOIN members m ON l.id = m.land_id "
            "WHERE l.guild_id = ? AND m.user_id = ?",
            (guild_id, user_id),
        )
        if member_land or not include_officers:
            return member_land
        return await conn.fetchone(
            "SELECT l.* FROM lands l JOIN officers o ON l.id = o.land_id "
            "WHERE l.guild_id = ? AND o.user_id = ? ORDER BY l.id LIMIT 1", (guild_id, user_id))


async def get_all_lands(guild_id: int) -> list[dict]:
    """Get all registered lands in this guild ordered by name."""
    async with DBConnection() as conn:
        return await conn.fetchall(
            "SELECT * FROM lands WHERE guild_id = ? ORDER BY name ASC",
            (guild_id,),
        )


async def delete_land(land_id: int):
    """Delete a land by ID (cascades to members, requests, purchases, officers, and rotation)."""
    async with DBConnection() as conn, conn.transaction():
        row = await conn.fetchone("SELECT guild_id FROM lands WHERE id = ?", (land_id,))
        guild_id = row["guild_id"] if row else None
        await conn.execute("DELETE FROM officers WHERE land_id = ?", (land_id,))
        await conn.execute("DELETE FROM rotation_order WHERE land_id = ?", (land_id,))
        await conn.execute("DELETE FROM lands WHERE id = ?", (land_id,))
    if guild_id:
        await renumber_rotation(guild_id)


# ── Member helpers ────────────────────────────────────────────────────

async def change_land_roster(guild_id, land_id, actor_id, *, staff, user_id, action):
    """Apply a roster decision and its officer change in one transaction."""
    if action not in ("add", "remove", "promote"):
        raise ValueError("Unknown roster action.")
    async with DBConnection() as conn, conn.transaction():
        if IS_POSTGRES:
            # Competing settlements can both try to register the same Discord user.
            await conn.execute("SELECT pg_advisory_xact_lock(?::bigint)", (-user_id,))
        lock = " FOR UPDATE" if IS_POSTGRES else ""
        land = await conn.fetchone("SELECT * FROM lands WHERE guild_id=? AND id=?" + lock, (guild_id, land_id))
        if not land:
            raise ValueError("This settlement is no longer registered here.")
        if actor_id != land["owner_id"] and not staff:
            raise ValueError("Only the settlement owner or staff can manage this roster.")
        if user_id == land["owner_id"]:
            raise ValueError("This person is the settlement owner.")

        target = (land_id, user_id)
        member = await conn.fetchone("SELECT 1 FROM members WHERE land_id=? AND user_id=?", target)
        officer = await conn.fetchone("SELECT 1 FROM officers WHERE land_id=? AND user_id=?", target)
        if action == "remove":
            if not member and not officer:
                raise ValueError("This person is not a member of this settlement.")
            await conn.execute("DELETE FROM officers WHERE land_id=? AND user_id=?", target)
            await conn.execute("DELETE FROM members WHERE land_id=? AND user_id=?", target)
        else:
            if action == "add" and member:
                raise ValueError("This person is already a member of this settlement.")
            if action == "promote" and officer:
                raise ValueError("This person is already an officer here.")
            if not member and action == "add":
                other = await conn.fetchone(
                    "SELECT name FROM lands l WHERE guild_id=? AND id<>? AND (owner_id=? OR EXISTS "
                    "(SELECT 1 FROM members m WHERE m.land_id=l.id AND m.user_id=?)) LIMIT 1",
                    (guild_id, land_id, user_id, user_id))
                if other:
                    raise ValueError(f"This person already belongs to {other['name']} on this server.")
            if not member:
                await conn.execute("INSERT INTO members (land_id,user_id) VALUES (?,?)", target)
            if action == "promote":
                await conn.execute("INSERT INTO officers (land_id,user_id) VALUES (?,?)", target)
        count = await conn.fetchone("SELECT COUNT(*) AS n FROM members WHERE land_id=?", (land_id,))
        return land, count["n"] + (land["bonus_members"] or 0), bool(officer)


async def add_member(land_id: int, user_id: int):
    async with DBConnection() as conn:
        if IS_POSTGRES:
            await conn.execute(
                "INSERT INTO members (land_id, user_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
                (land_id, user_id),
            )
        else:
            await conn.execute(
                "INSERT OR IGNORE INTO members (land_id, user_id) VALUES (?, ?)",
                (land_id, user_id),
            )


async def remove_member(land_id: int, user_id: int) -> bool:
    async with DBConnection() as conn:
        row = await conn.fetchone("SELECT 1 FROM members WHERE land_id = ? AND user_id = ?", (land_id, user_id))
        if not row:
            return False
        await conn.execute("DELETE FROM members WHERE land_id = ? AND user_id = ?", (land_id, user_id))
        return True


async def get_member_count(land_id: int) -> int:
    async with DBConnection() as conn:
        m_row = await conn.fetchone("SELECT COUNT(*) as count FROM members WHERE land_id = ?", (land_id,))
        l_row = await conn.fetchone("SELECT bonus_members FROM lands WHERE id = ?", (land_id,))
        discord_count = m_row["count"] if m_row else 0
        bonus_count = (l_row["bonus_members"] if l_row and "bonus_members" in l_row and l_row["bonus_members"] else 0)
        return discord_count + bonus_count


async def update_bonus_members(land_id: int, bonus_members: int):
    async with DBConnection() as conn:
        await conn.execute("UPDATE lands SET bonus_members = ? WHERE id = ?", (bonus_members, land_id))


async def get_members(land_id: int) -> list[int]:
    async with DBConnection() as conn:
        rows = await conn.fetchall("SELECT user_id FROM members WHERE land_id = ?", (land_id,))
        return [r["user_id"] for r in rows]


# ── Officer helpers ───────────────────────────────────────────────────

async def add_officer(land_id: int, user_id: int):
    """Designate a member as an officer of a land."""
    async with DBConnection() as conn:
        if IS_POSTGRES:
            await conn.execute(
                "INSERT INTO officers (land_id, user_id) VALUES (?, ?) ON CONFLICT DO NOTHING",
                (land_id, user_id),
            )
        else:
            await conn.execute(
                "INSERT OR IGNORE INTO officers (land_id, user_id) VALUES (?, ?)",
                (land_id, user_id),
            )


async def remove_officer(land_id: int, user_id: int) -> bool:
    """Remove an officer designation."""
    async with DBConnection() as conn:
        row = await conn.fetchone("SELECT 1 FROM officers WHERE land_id = ? AND user_id = ?", (land_id, user_id))
        if not row:
            return False
        await conn.execute("DELETE FROM officers WHERE land_id = ? AND user_id = ?", (land_id, user_id))
        return True


async def get_officers(land_id: int) -> list[int]:
    """Get all officer user IDs for a land."""
    async with DBConnection() as conn:
        rows = await conn.fetchall("SELECT user_id FROM officers WHERE land_id = ?", (land_id,))
        return [r["user_id"] for r in rows]


async def is_officer(land_id: int, user_id: int) -> bool:
    """Check if a user is an officer of a land."""
    async with DBConnection() as conn:
        row = await conn.fetchone("SELECT 1 FROM officers WHERE land_id = ? AND user_id = ?", (land_id, user_id))
        return row is not None


# ── Claim request helpers ─────────────────────────────────────────────

async def create_claim_request(land_id: int, chunks_requested: int, purpose: str, *,
                               guild=None, actor=None, weekly_only=False, after_purchase_id=None) -> int | None:
    import bank_store
    if guild is None:
        existing_land = await get_land_by_id(land_id)
        if not existing_land:
            raise ValueError("This settlement is no longer registered here.")
        guild = existing_land["guild_id"]
    async with bank_store.write(guild) as conn:
        at = bank_store.now()
        land = await conn.fetchone("SELECT guild_id,owner_id FROM lands WHERE id=?" +
                                   (" FOR UPDATE" if IS_POSTGRES else ""), (land_id,))
        if not land or land["guild_id"] != guild:
            raise ValueError("This settlement is no longer registered here.")
        if actor is not None:
            if land["owner_id"] != actor and not await conn.fetchone(
                    "SELECT 1 FROM members WHERE land_id=? AND user_id=?", (land_id, actor)):
                raise ValueError("Only the settlement owner or a registered member can request banners here.")
            rows = await conn.fetchall("SELECT key,value FROM config WHERE guild_id=? "
                                       "AND key IN ('max_queue_chunks','claim_mode')", (guild,))
            settings = {r["key"]: r["value"] for r in rows}
            if weekly_only and settings.get("claim_mode") == "rotation":
                raise ValueError("This server uses the daily rotation.")
            if weekly_only:
                from datetime import timedelta
                monday = (at - timedelta(days=at.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
                if await conn.fetchone("SELECT id FROM claim_requests WHERE land_id=? AND status='approved' "
                                       "AND (approved_at IS NULL OR approved_at>?) LIMIT 1",
                                       (land_id, (at-timedelta(days=7)).isoformat())):
                    raise ValueError("This settlement already has an offer. Refresh its profile to review it.")
                purchase = await conn.fetchone("SELECT id FROM purchases WHERE land_id=? AND type='normal' AND purchased_at>=? "
                                               "ORDER BY purchased_at DESC LIMIT 1", (land_id, monday.isoformat()))
                if purchase and purchase["id"] != after_purchase_id:
                    raise ValueError("This settlement has since used its weekly purchase. Reopen its profile to request for next week.")
            maximum = int(settings.get("max_queue_chunks", DEFAULT_CONFIG["max_queue_chunks"]))
            if not 1 <= chunks_requested <= maximum:
                raise ValueError(f"Request between 1 and {maximum:,} banners.")
            if purpose not in ("vault", "builds", "other"):
                raise ValueError("Choose Vault, Builds or Other.")
        existing = await conn.fetchone(
            "SELECT id FROM claim_requests WHERE land_id = ? AND status = 'pending'",
            (land_id,),
        )
        if existing:
            return None
        row = await conn.fetchone(
            "INSERT INTO claim_requests (land_id, chunks_requested, purpose, requested_at, status) "
            "VALUES (?, ?, ?, ?, 'pending') RETURNING id",
            (land_id, chunks_requested, purpose, at.isoformat()),
        )
        return row["id"]


async def get_pending_request(land_id: int) -> dict | None:
    async with DBConnection() as conn:
        return await conn.fetchone(
            "SELECT * FROM claim_requests WHERE land_id = ? AND status = 'pending' "
            "ORDER BY requested_at ASC LIMIT 1",
            (land_id,),
        )


async def get_approved_request(land_id: int) -> dict | None:
    async with DBConnection() as conn:
        return await conn.fetchone(
            "SELECT * FROM claim_requests WHERE land_id = ? AND status = 'approved' "
            "ORDER BY requested_at ASC LIMIT 1",
            (land_id,),
        )


async def get_all_pending_requests(guild_id: int) -> list[dict]:
    async with DBConnection() as conn:
        return await conn.fetchall(
            "SELECT cr.*, l.name as land_name, l.chunks, l.owner_id "
            "FROM claim_requests cr "
            "JOIN lands l ON cr.land_id = l.id "
            "WHERE l.guild_id = ? AND cr.status = 'pending' "
            "ORDER BY cr.requested_at ASC",
            (guild_id,),
        )


async def update_request_status(request_id: int, status: str):
    expected = {"approved": "pending", "denied": "pending", "purchased": "approved", "expired": "approved"}
    if status not in expected:
        raise ValueError("Unsupported claim status transition")
    async with DBConnection() as conn:
        row = await conn.execute_returning_one("UPDATE claim_requests SET status=? WHERE id=? AND status=? RETURNING id",
                                               (status, request_id, expected[status]))
        return row is not None


async def approve_partial_request(request_id: int, chunks: int):
    """Allocation and approval change together, before checkout can read them."""
    async with DBConnection() as conn:
        row = await conn.execute_returning_one(
            "UPDATE claim_requests SET chunks_requested=?,status='approved' WHERE id=? AND status='pending' RETURNING id",
            (chunks, request_id))
        return row is not None


async def update_request_chunks(request_id: int, new_chunks: int):
    async with DBConnection() as conn:
        await conn.execute(
            "UPDATE claim_requests SET chunks_requested = ? WHERE id = ? AND status='pending'",
            (new_chunks, request_id),
        )


async def get_expired_approved_requests(guild_id: int, days: int = 7) -> list[dict]:
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    async with DBConnection() as conn:
        return await conn.fetchall(
            "SELECT cr.*, l.name as land_name, l.chunks, l.owner_id "
            "FROM claim_requests cr "
            "JOIN lands l ON cr.land_id = l.id "
            "WHERE l.guild_id = ? AND cr.status = 'approved' AND COALESCE(cr.approved_at, cr.requested_at) <= ? "
            "ORDER BY cr.requested_at ASC",
            (guild_id, cutoff),
        )


# ── Purchase helpers ──────────────────────────────────────────────────

async def record_purchase(land_id: int, purchase_type: str, price_paid: int):
    from banner_account import record_allocation_sale
    import bank_store
    async with DBConnection() as conn:
        land = await conn.fetchone("SELECT guild_id FROM lands WHERE id=?", (land_id,))
    if not land:
        raise ValueError("This settlement no longer exists.")
    guild = land["guild_id"]
    async with bank_store.write(guild) as conn:
        await record_allocation_sale(conn, guild, land_id, purchase_type, price_paid, 1, bank_store.now())


async def get_normal_purchase_this_week(land_id: int, *, at=None) -> dict | None:
    from datetime import timedelta
    now = at or datetime.now(timezone.utc)
    days_since_monday = now.weekday()
    last_monday = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days_since_monday)
    reset_iso = last_monday.isoformat()

    async with DBConnection() as conn:
        return await conn.fetchone(
            "SELECT * FROM purchases WHERE land_id = ? AND type = 'normal' AND purchased_at >= ? "
            "ORDER BY purchased_at DESC LIMIT 1",
            (land_id, reset_iso),
        )


# ── Reserve helpers ───────────────────────────────────────────────────

async def get_reserve(guild_id: int) -> dict:
    async with DBConnection() as conn:
        row = await conn.fetchone("SELECT * FROM reserve WHERE guild_id = ?", (guild_id,))
        if not row:
            if IS_POSTGRES:
                await conn.execute(
                    "INSERT INTO reserve (guild_id, total_blocks, protected_min, leftover_blocks) VALUES (?, 0, 3, 0) "
                    "ON CONFLICT (guild_id) DO NOTHING",
                    (guild_id,),
                )
            else:
                await conn.execute(
                    "INSERT OR IGNORE INTO reserve (guild_id, total_blocks, protected_min, leftover_blocks) VALUES (?, 0, 3, 0)",
                    (guild_id,),
                )
            row = await conn.fetchone("SELECT * FROM reserve WHERE guild_id = ?", (guild_id,))
        return row


async def update_reserve_blocks(guild_id: int, new_total: int):
    async with DBConnection() as conn:
        await get_reserve(guild_id)
        await conn.execute(
            "UPDATE reserve SET total_blocks = ? WHERE guild_id = ?",
            (new_total, guild_id),
        )


async def add_reserve_blocks(guild_id: int, amount: int):
    async with DBConnection() as conn:
        await get_reserve(guild_id)
        await conn.execute(
            "UPDATE reserve SET total_blocks = total_blocks + ? WHERE guild_id = ?",
            (amount, guild_id),
        )


async def update_leftover_blocks(guild_id: int, new_total: int):
    async with DBConnection() as conn:
        await get_reserve(guild_id)
        await conn.execute(
            "UPDATE reserve SET leftover_blocks = ? WHERE guild_id = ?",
            (new_total, guild_id),
        )


async def add_leftover_blocks(guild_id: int, amount: int):
    async with DBConnection() as conn:
        await get_reserve(guild_id)
        await conn.execute(
            "UPDATE reserve SET leftover_blocks = leftover_blocks + ? WHERE guild_id = ?",
            (amount, guild_id),
        )


async def update_protected_min(guild_id: int, protected_min: int):
    async with DBConnection() as conn:
        await get_reserve(guild_id)
        await conn.execute(
            "UPDATE reserve SET protected_min = ? WHERE guild_id = ?",
            (protected_min, guild_id),
        )


# ── Auction helpers ───────────────────────────────────────────────────

async def create_auction(guild_id: int, blocks_offered: int, started_at: str, ends_at: str) -> int:
    async with DBConnection() as conn:
        if IS_POSTGRES:
            row = await conn.fetchone(
                "INSERT INTO auctions (guild_id, status, blocks_offered, started_at, ends_at) "
                "VALUES (?, 'active', ?, ?, ?) RETURNING id",
                (guild_id, blocks_offered, started_at, ends_at),
            )
            return row["id"]
        else:
            await conn.execute(
                "INSERT INTO auctions (guild_id, status, blocks_offered, started_at, ends_at) "
                "VALUES (?, 'active', ?, ?, ?)",
                (guild_id, blocks_offered, started_at, ends_at),
            )
            row = await conn.fetchone("SELECT last_insert_rowid() as id")
            return row["id"]


async def get_active_auction(guild_id: int) -> dict | None:
    async with DBConnection() as conn:
        return await conn.fetchone(
            "SELECT * FROM auctions WHERE guild_id = ? AND status = 'active' ORDER BY id DESC LIMIT 1",
            (guild_id,),
        )


async def place_auction_bid(auction_id: int, land_id: int, bid_amount: int):
    now = datetime.now(timezone.utc).isoformat()
    async with DBConnection() as conn:
        if IS_POSTGRES:
            await conn.execute(
                "INSERT INTO auction_bids (auction_id, land_id, bid_amount, bid_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (auction_id, land_id) DO UPDATE SET bid_amount = EXCLUDED.bid_amount, bid_at = EXCLUDED.bid_at",
                (auction_id, land_id, bid_amount, now),
            )
        else:
            await conn.execute(
                "INSERT INTO auction_bids (auction_id, land_id, bid_amount, bid_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(auction_id, land_id) DO UPDATE SET bid_amount = excluded.bid_amount, bid_at = excluded.bid_at",
                (auction_id, land_id, bid_amount, now),
            )


async def get_auction_bids(auction_id: int) -> list[dict]:
    """Get all bids for an auction ordered highest bid first."""
    async with DBConnection() as conn:
        return await conn.fetchall(
            "SELECT b.*, l.name as land_name, l.owner_id, l.chunks FROM auction_bids b "
            "JOIN lands l ON b.land_id = l.id WHERE b.auction_id = ? ORDER BY b.bid_amount DESC, b.bid_at ASC",
            (auction_id,),
        )


async def close_auction(auction_id: int):
    async with DBConnection() as conn:
        await conn.execute("UPDATE auctions SET status = 'ended' WHERE id = ?", (auction_id,))


async def cancel_auction(auction_id: int):
    async with DBConnection() as conn:
        await conn.execute("UPDATE auctions SET status = 'cancelled' WHERE id = ?", (auction_id,))


# ── Rotation helpers ──────────────────────────────────────────────────

async def renumber_rotation(guild_id: int):
    """Strictly cleans and renumbers all lands in the rotation to 1, 2, ..., N."""
    async with DBConnection() as conn:
        # Delete any rotation entries pointing to lands that don't exist anymore
        await conn.execute(
            "DELETE FROM rotation_order WHERE guild_id = ? AND land_id NOT IN (SELECT id FROM lands WHERE guild_id = ?)",
            (guild_id, guild_id),
        )
        rows = await conn.fetchall(
            "SELECT id FROM rotation_order WHERE guild_id = ? ORDER BY position ASC, id ASC",
            (guild_id,),
        )
        for idx, r in enumerate(rows, start=1):
            await conn.execute(
                "UPDATE rotation_order SET position = ? WHERE id = ?",
                (idx, r["id"]),
            )


async def get_rotation_order(guild_id: int) -> list[dict]:
    """Get all lands in the rotation for this guild, ordered by position (auto-renumbered)."""
    await renumber_rotation(guild_id)
    async with DBConnection() as conn:
        return await conn.fetchall(
            "SELECT r.*, l.name as land_name, l.owner_id, l.chunks FROM rotation_order r "
            "JOIN lands l ON r.land_id = l.id WHERE r.guild_id = ? ORDER BY r.position ASC",
            (guild_id,),
        )


async def add_to_rotation(guild_id: int, land_id: int, position: int = None):
    """Add a land to the rotation. If position is None, add to the end."""
    async with DBConnection() as conn:
        if position is None or position < 1:
            row = await conn.fetchone(
                "SELECT COALESCE(MAX(position), 0) + 1 as next_pos FROM rotation_order WHERE guild_id = ?",
                (guild_id,),
            )
            position = row["next_pos"]
        else:
            # Shift existing entries down to make room
            await conn.execute(
                "UPDATE rotation_order SET position = position + 1 WHERE guild_id = ? AND position >= ?",
                (guild_id, position),
            )
        if IS_POSTGRES:
            await conn.execute(
                "INSERT INTO rotation_order (guild_id, land_id, position) VALUES (?, ?, ?) "
                "ON CONFLICT (guild_id, land_id) DO UPDATE SET position = EXCLUDED.position",
                (guild_id, land_id, position),
            )
        else:
            await conn.execute(
                "INSERT OR REPLACE INTO rotation_order (guild_id, land_id, position) VALUES (?, ?, ?)",
                (guild_id, land_id, position),
            )
    await renumber_rotation(guild_id)


async def remove_from_rotation(guild_id: int, land_id: int) -> bool:
    """Remove a land from the rotation and auto-renumber remaining lands."""
    async with DBConnection() as conn:
        row = await conn.fetchone(
            "SELECT 1 FROM rotation_order WHERE guild_id = ? AND land_id = ?",
            (guild_id, land_id),
        )
        if not row:
            return False
        await conn.execute(
            "DELETE FROM rotation_order WHERE guild_id = ? AND land_id = ?",
            (guild_id, land_id),
        )
    await renumber_rotation(guild_id)
    return True


async def move_to_bottom(guild_id: int, land_id: int):
    """Move a land to the bottom of the rotation and renumber."""
    async with DBConnection() as conn:
        row = await conn.fetchone(
            "SELECT position FROM rotation_order WHERE guild_id = ? AND land_id = ?",
            (guild_id, land_id),
        )
        if not row:
            return
        max_row = await conn.fetchone(
            "SELECT COALESCE(MAX(position), 0) as max_pos FROM rotation_order WHERE guild_id = ?",
            (guild_id,),
        )
        max_pos = max_row["max_pos"]
        await conn.execute(
            "UPDATE rotation_order SET position = ? WHERE guild_id = ? AND land_id = ?",
            (max_pos + 1, guild_id, land_id),
        )
    await renumber_rotation(guild_id)


async def set_rotation_position(guild_id: int, land_id: int, new_position: int):
    """Move a land to a specific position in the rotation."""
    await remove_from_rotation(guild_id, land_id)
    await add_to_rotation(guild_id, land_id, new_position)


async def create_rotation_offer(guild_id: int, land_id: int, message_id: int = None) -> int:
    """Create a new rotation offer record."""
    now = datetime.now(timezone.utc).isoformat()
    async with DBConnection() as conn:
        if IS_POSTGRES:
            row = await conn.fetchone(
                "INSERT INTO rotation_offers (guild_id, land_id, message_id, status, offered_at) "
                "VALUES (?, ?, ?, 'pending', ?) RETURNING id",
                (guild_id, land_id, message_id, now),
            )
            return row["id"]
        else:
            await conn.execute(
                "INSERT INTO rotation_offers (guild_id, land_id, message_id, status, offered_at) "
                "VALUES (?, ?, ?, 'pending', ?)",
                (guild_id, land_id, message_id, now),
            )
            row = await conn.fetchone("SELECT last_insert_rowid() as id")
            return row["id"]


async def update_rotation_offer(offer_id: int, status: str, message_id: int = None):
    """Update a rotation offer's status and optionally its message_id."""
    now = datetime.now(timezone.utc).isoformat()
    async with DBConnection() as conn:
        if message_id is not None:
            await conn.execute(
                "UPDATE rotation_offers SET status = ?, message_id = ?, resolved_at = ? WHERE id = ?",
                (status, message_id, now, offer_id),
            )
        else:
            await conn.execute(
                "UPDATE rotation_offers SET status = ?, resolved_at = ? WHERE id = ?",
                (status, now, offer_id),
            )


async def get_pending_rotation_offer(guild_id: int) -> dict | None:
    """Get the currently pending rotation offer for a guild."""
    async with DBConnection() as conn:
        return await conn.fetchone(
            "SELECT o.*, l.name as land_name, l.owner_id, l.chunks FROM rotation_offers o "
            "JOIN lands l ON o.land_id = l.id "
            "WHERE o.guild_id = ? AND o.status = 'pending' ORDER BY o.id DESC LIMIT 1",
            (guild_id,),
        )


async def get_last_rotation_date(guild_id: int) -> str | None:
    """Get the date string (YYYY-MM-DD) of the last rotation offer for this guild."""
    async with DBConnection() as conn:
        row = await conn.fetchone(
            "SELECT offered_at FROM rotation_offers WHERE guild_id = ? ORDER BY id DESC LIMIT 1",
            (guild_id,),
        )
        if row and row["offered_at"]:
            return row["offered_at"][:10]  # YYYY-MM-DD
        return None


async def get_rotation_offers_today(guild_id: int, date_str: str) -> list[dict]:
    """Get all rotation offers for a guild on a specific date."""
    async with DBConnection() as conn:
        return await conn.fetchall(
            "SELECT o.*, l.name as land_name, l.owner_id, l.chunks FROM rotation_offers o "
            "JOIN lands l ON o.land_id = l.id "
            "WHERE o.guild_id = ? AND o.offered_at LIKE ? ORDER BY o.id ASC",
            (guild_id, date_str + "%"),
        )


# ── Block Ledger helpers ───────────────────────────────────────────────

async def record_ledger_entry(conn, land_id, guild_id, kind, blocks, note, actor, at):
    row = await conn.execute_returning_one(
        "INSERT INTO block_ledger (land_id,guild_id,type,blocks,note,recorded_by,created_at) "
        "VALUES (?,?,?,?,?,?,?) RETURNING id", (land_id,guild_id,kind,blocks,note,actor,at.isoformat()))
    return row["id"]


async def add_ledger_owed(land_id: int, guild_id: int, blocks: int, note: str = None, recorded_by: int = None,
                          *, expected_revision=None):
    """Record that a land is owed N blocks (e.g. rotation accepted)."""
    import bank_store
    async with bank_store.write(guild_id) as conn:
        if expected_revision is not None:
            await check_delivery_snapshot(conn, guild_id, land_id, None, expected_revision)
        await record_ledger_entry(conn,land_id,guild_id,"owed",blocks,note,recorded_by,bank_store.now())


async def check_delivery_snapshot(conn, guild_id, land_id, blocks, revision):
    row = await conn.fetchone(
        "SELECT MAX(b.id) AS revision, SUM(CASE WHEN b.type='owed' THEN b.blocks ELSE -b.blocks END) AS outstanding "
        "FROM lands l LEFT JOIN block_ledger b ON b.land_id=l.id AND b.guild_id=l.guild_id "
        "WHERE l.guild_id=? AND l.id=? GROUP BY l.id", (guild_id,land_id))
    if not row or (row["revision"] or 0) != revision:
        raise ValueError("The delivery ledger has changed. Refresh the settlement before recording another delivery.")
    if blocks is not None and not 1 <= blocks <= (row["outstanding"] or 0):
        raise ValueError("Choose a quantity within the banners still awaiting delivery.")


async def add_ledger_delivered(land_id: int, guild_id: int, blocks: int, note: str = None, recorded_by: int = None,
                               *, expected_revision=None):
    """Record that N blocks were delivered to a land."""
    import bank_store
    async with bank_store.write(guild_id) as conn:
        if expected_revision is not None:
            await check_delivery_snapshot(conn,guild_id,land_id,blocks,expected_revision)
        await record_ledger_entry(conn,land_id,guild_id,"delivered",blocks,note,recorded_by,bank_store.now())


async def get_ledger_balance(land_id: int) -> dict:
    """Return total owed, total delivered, and outstanding for a land."""
    async with DBConnection() as conn:
        owed_row = await conn.fetchone(
            "SELECT COALESCE(SUM(blocks), 0) as total FROM block_ledger WHERE land_id = ? AND type = 'owed'",
            (land_id,),
        )
        delivered_row = await conn.fetchone(
            "SELECT COALESCE(SUM(blocks), 0) as total FROM block_ledger WHERE land_id = ? AND type = 'delivered'",
            (land_id,),
        )
        total_owed = owed_row["total"] if owed_row else 0
        total_delivered = delivered_row["total"] if delivered_row else 0
        return {
            "owed": total_owed,
            "delivered": total_delivered,
            "outstanding": total_owed - total_delivered,
        }


async def get_ledger_history(land_id: int, limit: int | None = 10) -> list[dict]:
    """Return the last N ledger entries for a land, newest first."""
    async with DBConnection() as conn:
        return await conn.fetchall(
            "SELECT * FROM block_ledger WHERE land_id = ? ORDER BY id DESC" + (" LIMIT ?" if limit is not None else ""),
            (land_id, limit) if limit is not None else (land_id,),
        )


async def get_all_ledger_status(guild_id: int, land_id: int = None) -> list[dict]:
    """Read delivery and payment counts without joining individual deliveries to purchases."""
    import banner_store
    import bank_store
    params = (guild_id, land_id) if land_id is not None else (guild_id,)
    async with bank_store.write(guild_id) as conn:
        rows = await conn.fetchall(
            "SELECT l.id as land_id, l.name as land_name, l.owner_id, COALESCE(MAX(b.id),0) AS ledger_revision, "
            "COALESCE(SUM(CASE WHEN b.type = 'owed' THEN b.blocks ELSE 0 END), 0) as total_owed, "
            "COALESCE(SUM(CASE WHEN b.type = 'delivered' THEN b.blocks ELSE 0 END), 0) as total_delivered "
            "FROM lands l "
            "LEFT JOIN block_ledger b ON l.id=b.land_id AND l.guild_id=b.guild_id "
            "WHERE l.guild_id=?" + (" AND l.id=?" if land_id is not None else "") +
            " GROUP BY l.id,l.name,l.owner_id", params)
        payments = await conn.fetchall(banner_store.payment_counts_query(by_land=True, filter_land=land_id is not None), params*2)
        lands = {row["land_id"]: row for row in rows}
        for payment in payments:
            # Bank receipts outlive the land. Its delivery ledger may have been removed.
            land = lands.setdefault(payment["land_id"], dict(land_id=payment["land_id"], land_name=payment["land_name"],
                                    owner_id=None,total_owed=0,total_delivered=0))
            land["payments"] = payment
        for land in lands.values():
            land["outstanding"] = land["total_owed"] - land["total_delivered"]
            land.setdefault("payments", {})
        return sorted(lands.values(), key=lambda row: (-row["payments"].get("due_ems", 0),
                      -row["outstanding"], row["land_name"].casefold(), row["land_id"]))
