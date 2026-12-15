"""Actual banner inventories. Production estimates and bank entries are separate."""

from typing import NamedTuple

import bank_store as bank
import database as db
from weekly_claims import reserve_row


MAX_COUNT = 2_147_483_647


class Pools(NamedTuple):
    guild: int
    reserve: int
    leftovers: int
    minimum: int

    @classmethod
    def from_row(cls, row):
        return cls(row["guild_id"], row["total_blocks"], row["leftover_blocks"], row["protected_min"])

    @property
    def available(self):
        return max(0, self.reserve - self.minimum)

    @property
    def total(self):
        return self.reserve + self.leftovers

    def change(self, action, amount, *, relative=False):
        if type(amount) is not int:
            raise ValueError("Enter a whole number of banners.")
        if action in ("reserve", "leftovers", "minimum"):
            target = amount + (getattr(self, action) if relative else 0)
            result = self._replace(**{action: target})
        elif action in ("to_reserve", "to_leftovers"):
            if amount <= 0:
                raise ValueError("Move at least one banner.")
            if action == "to_leftovers" and amount > self.available:
                raise ValueError(f"Only {self.available:,} reserve banners are above the protected minimum.")
            if action == "to_reserve" and amount > self.leftovers:
                raise ValueError(f"Only {self.leftovers:,} leftover banners are available.")
            delta = amount if action == "to_reserve" else -amount
            result = self._replace(reserve=self.reserve+delta, leftovers=self.leftovers-delta)
        else:
            raise ValueError("Choose a supported inventory action.")
        if not all(0 <= n <= MAX_COUNT for n in (result.reserve, result.leftovers, result.minimum)):
            raise ValueError(f"Each pool and the protected minimum must stay between 0 and {MAX_COUNT:,}.")
        return result


async def read(guild):
    return Pools.from_row(await db.get_reserve(guild))


async def locked(conn, guild, expected):
    current = Pools.from_row(await reserve_row(conn, guild))
    if expected is not None and current != expected:
        raise ValueError("Banner stock changed. Review the refreshed counts before trying again.")
    return current


async def adjust(guild, action, amount, *, relative=False, expected=None):
    """Use the same guild transaction and stock lock as checkout and weekly allocation."""
    async with bank.write(guild) as conn:
        old = await locked(conn, guild, expected)
        new = old.change(action, amount, relative=relative)
        await conn.execute("UPDATE reserve SET total_blocks=?,leftover_blocks=?,protected_min=? WHERE guild_id=?",
                           (new.reserve, new.leftovers, new.minimum, guild))
        if action == "minimum":
            await conn.execute("INSERT INTO config (guild_id,key,value) VALUES (?,'protected_min',?) "
                               "ON CONFLICT (guild_id,key) DO UPDATE SET value=excluded.value",
                               (guild, str(new.minimum)))
        return new
