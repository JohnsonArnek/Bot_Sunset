"""Claim banner inventory for the staff panel and public reserve report."""

from functools import partial

import discord

import banner_account
import banner_pools as pools
import database as db
import models
import weekly_claims as weekly
from cogs.banner_checkout import pool_card
from cogs.land_members import is_staff
from cogs.private_screen import Menu, ScreenLink
from cogs.report_view import clip


LABELS = {
    "reserve": "Edit reserve",
    "leftovers": "Edit leftovers",
    "minimum": "Protected minimum",
    "to_reserve": "Leftovers → reserve",
    "to_leftovers": "Reserve → leftovers",
}


class StaffMenu(Menu):
    async def interaction_check(self, interaction):
        if not await super().interaction_check(interaction):
            return False
        if await is_staff(interaction):
            return True
        await interaction.response.send_message("Only staff can manage claim banners.", ephemeral=True)
        return False


async def inventory(stock):
    price = models.reserve_price(await db.get_full_block_cost(stock.guild))
    held = min(stock.minimum, stock.reserve)
    summary = (f"**{stock.total:,}** in both pools · **{stock.available+stock.leftovers:,}** for sale"
               f" · **{held:,}** protected")
    embed = discord.Embed(title="Claim banners", description=summary, colour=discord.Colour.teal())
    embed.add_field(name=f"Reserve · {stock.reserve:,}", value=(
        f"**{stock.available:,}** for sale at **{price:,} ems** each\n"
        f"Protected minimum · **{stock.minimum:,}**"
        + (f"\n**{stock.minimum-stock.reserve:,}** below minimum" if stock.reserve < stock.minimum else "")))
    embed.add_field(name=f"Leftovers · {stock.leftovers:,}",
                    value=f"**{stock.leftovers:,}** for sale\nNormal settlement price")
    auction = await db.get_active_auction(stock.guild)
    if auction:
        offered = auction["blocks_offered"]
        text = f"**{offered:,}** offered from the same reserve. Stock is deducted when the auction settles."
        if offered > stock.available:
            text += f" **{offered-stock.available:,}** more offered than currently available."
        embed.add_field(name=f"Active auction #{auction['id']}", value=text, inline=False)
    return embed


async def owner_checkout(i):
    from cogs.settlement_profile import profile_card
    land = await db.get_land_by_owner(i.guild_id, i.user.id)
    if not land:
        raise ValueError("Only a settlement owner can purchase banners.")
    return await pool_card(i, land["id"], partial(profile_card, land_id=land["id"], private=True))


async def public_card(i):
    embed = await inventory(await pools.read(i.guild_id))
    embed.set_footer(text="Open privately for current counts · Settlement owners can buy one banner at a time")
    view = discord.ui.View(timeout=900)
    view.add_item(ScreenLink("Buy banners", owner_checkout))
    view.add_item(ScreenLink("Open privately", open_for_reader))
    return embed, view


async def open_for_reader(i):
    if await is_staff(i):
        return await management(i)
    embed = await inventory(await pools.read(i.guild_id))
    embed.set_footer(text="Private stock report · Refresh to check current counts")
    view = Menu(i)
    view.button("Refresh", open_for_reader)
    if await db.get_land_by_owner(i.guild_id, i.user.id):
        view.add_item(ScreenLink("Buy banners", owner_checkout))
    return embed, view


async def management(i):
    if not await is_staff(i):
        raise PermissionError
    stock = await pools.read(i.guild_id)
    embed = await inventory(stock)
    queued = await db.get_all_pending_requests(i.guild_id)
    offers = await weekly.offers(i.guild_id)
    ledger = await db.get_all_ledger_status(i.guild_id)
    waiting = sum(max(0, r["outstanding"]) for r in ledger if r["owner_id"] is not None)
    embed.add_field(name="Outside the two pools",
                    value=f"**{sum(r['chunks_requested'] for r in queued):,}** requested · "
                          f"**{sum(r['chunks_requested'] for r in offers):,}** offered to owners · "
                          f"**{waiting:,}** awaiting delivery", inline=False)
    embed.add_field(name="Manage stock",
                    value="Edit a count to correct the inventory. Move banners between pools to change their sale price.",
                    inline=False)
    embed.set_footer(text="Stock corrections do not record a sale or move emeralds · Review changes before saving")
    view = StaffMenu(i)
    for action in LABELS:
        view.add_item(ChangeButton(stock, action))
    view.button("Free grant", grant_list, row=1, disabled=stock.available == 0)
    view.button("Refresh", management, row=2, style=discord.ButtonStyle.primary)
    from cogs.attention import staff_screen
    from cogs.ledger import ledger_report
    view.add_item(ScreenLink("Claim queue", partial(staff_screen, screen="queue"), row=2))
    view.add_item(ScreenLink("Delivery ledger", partial(ledger_report, page=1, selection=None), row=2))
    if i.permissions.administrator:
        from cogs.admin_actions import costs_card
        view.add_item(ScreenLink("Banner costs", costs_card, row=2))
    return embed, view


class ChangeButton(discord.ui.Button):
    def __init__(self, stock, action):
        disabled = ((action == "to_reserve" and not stock.leftovers)
                    or (action == "to_leftovers" and not stock.available))
        super().__init__(label=LABELS[action], row=1 if action.startswith("to_") else 0, disabled=disabled)
        self.stock, self.action = stock, action

    async def callback(self, interaction):
        if await self.view.interaction_check(interaction):
            await interaction.response.send_modal(ChangeForm(self.view, self.stock, self.action))


class ChangeForm(discord.ui.Modal):
    def __init__(self, source, stock, action):
        super().__init__(title=LABELS[action], timeout=240)
        self.source, self.stock, self.action = source, stock, action
        self.move = action.startswith("to_")
        label = "Banners to move" if self.move else f"Now {getattr(stock, action):,} · total or +/- change"
        self.amount = discord.ui.TextInput(label=label, max_length=11,
                                           placeholder="Enter a quantity" if self.move else "10 sets the count, +3 adds, -2 subtracts")
        self.add_item(self.amount)

    async def on_submit(self, interaction):
        value = self.amount.value.strip()
        relative = not self.move and value.startswith(("+", "-"))
        if not value.isascii() or not (value[1:] if relative else value).isdecimal():
            return await interaction.response.send_message("Use a whole number in the format shown.", ephemeral=True)
        amount = int(value)
        old = self.stock
        try:
            new = old.change(self.action, amount, relative=relative)
        except ValueError as exc:
            return await interaction.response.send_message(str(exc), ephemeral=True)
        if old == new:
            return await interaction.response.send_message("Those counts are unchanged.", ephemeral=True)

        async def commit(i):
            saved = await pools.adjust(i.guild_id, self.action, amount, relative=relative, expected=old)
            return f"Saved · {saved.reserve:,} reserve · {saved.leftovers:,} leftovers · minimum {saved.minimum:,}."

        async def preview(i):
            embed = await inventory(new)
            embed.title = f"Review · {LABELS[self.action]}"
            embed.description = (f"Reserve **{old.reserve:,} → {new.reserve:,}** · "
                                 f"Leftovers **{old.leftovers:,} → {new.leftovers:,}**\n"
                                 f"Protected minimum **{old.minimum:,} → {new.minimum:,}**\n"
                                 f"Total in both pools **{old.total:,} → {new.total:,}**")
            embed.set_footer(text="Inventory only · No sales, payments, creation or delivery entries")
            view = StaffMenu(i)
            view.button("Confirm change", management, commit=commit, style=discord.ButtonStyle.success)
            view.button("Cancel", management)
            return embed, view

        await self.source.replace(interaction, preview)


async def grant_list(i, *, page=1):
    stock = await pools.read(i.guild_id)
    if not stock.available:
        return await management(i)
    async with db.DBConnection() as conn:
        rows = await conn.fetchall("SELECT id,name FROM lands WHERE guild_id=? ORDER BY LOWER(name),id LIMIT 21 OFFSET ?",
                                   (i.guild_id, (page-1)*20))
    embed = discord.Embed(title="Free reserve grant", colour=discord.Colour.gold(),
                          description="Choose a settlement to receive one free reserve banner." if rows else
                                      "No settlements on this page.")
    view = StaffMenu(i)
    if rows:
        options = [discord.SelectOption(label=clip(r["name"], 100), value=str(r["id"])) for r in rows[:20]]
        view.choices("Select a settlement", options, partial(grant_preview, stock=stock))
    view.pages(grant_list, page, len(rows) > 20, row=1)
    view.button("Back to banners", management, row=1)
    embed.set_footer(text=f"Page {page} · {stock.available:,} reserve banners above the minimum")
    return embed, view


async def grant_preview(i, *, choice, stock):
    land = await db.get_land_by_id(int(choice))
    if not land or land["guild_id"] != i.guild_id:
        raise LookupError
    name = clip(discord.utils.escape_markdown(land["name"]), 160)
    embed = await inventory(stock.change("reserve", -1, relative=True))
    embed.title = "Confirm free grant"
    embed.description = (f"**{name}** receives **1 chunk** for **0 ems**. This records a free allocation in the public account.\n"
                         f"Reserve **{stock.reserve:,} → {stock.reserve-1:,}** · {stock.available-1:,} still for sale.")
    view = StaffMenu(i)

    async def commit(click):
        chunks, remaining = await banner_account.strategic_grant(click.guild_id, land["id"], click.user.id,
                                                                  click.id, expected=stock)
        return f"Granted one free banner to **{name}** · {chunks:,} chunks · {remaining:,} in reserve."

    view.button("Confirm free grant", management, commit=commit, style=discord.ButtonStyle.danger)
    view.button("Cancel", management)
    return embed, view
