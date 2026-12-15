"""Use a fresh SQLite file or isolated guild IDs on a disposable PostgreSQL server."""

import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import database as db


class ScreenDatabase(unittest.IsolatedAsyncioTestCase):
    postgres = False

    async def asyncSetUp(self):
        self.enterContext(patch.object(db, "IS_POSTGRES", self.postgres))
        if self.postgres:
            url = os.environ.get("TEST_DATABASE_URL")
            if not url:
                self.skipTest("needs disposable PostgreSQL")
            self.guild = uuid4().int >> 66
            self.enterContext(patch.object(db, "DATABASE_URL", url))
            self.enterContext(patch.object(db, "_pool", None))
            self.enterContext(patch.object(db, "_pool_lock", asyncio.Lock()))
            self.addAsyncCleanup((await db._get_pool()).close)
        else:
            self.guild = 100
            temp = tempfile.TemporaryDirectory()
            self.addCleanup(temp.cleanup)
            self.enterContext(patch.object(db, "DB_PATH", str(Path(temp.name) / "screens.db")))
        self.other_guild = self.guild + 1
        await db.init_db()
