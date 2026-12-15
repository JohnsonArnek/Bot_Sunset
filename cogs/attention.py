"""Personal tasks and live staff shortcuts. Opening an alert never acts on it."""

from datetime import datetime, timedelta, timezone
from functools import partial

import discord

import database as db
import bank_store as bank
import banner_store
import quest_submissions as deeds
import weekly_claims as weekly
from cogs.ledger import _is_staff, ledger_report
from cogs.admin_actions import receipt_card
from cogs.claim_banners import management as claim_banners
from cogs.private_screen import ScreenLink, open_private
from cogs.queue_cog import queue_card
from cogs.settlement_profile import directory_card, profile_card
from cogs.quest_reviews import submission_screen
from cogs.report_view import ReportView, clip
from cogs.weekly_offers import offer_card


async def staff_screen(i, *, screen, land_id=None):
    if not await _is_staff(i):
        raise PermissionError
    if screen == "queue":
        return await queue_card(i.guild_id, private=True)
    if screen == "profile":
        return await profile_card(i, land_id=land_id, private=True)
    return await directory_card(i, private=True)


def deadline(value):
    dt = datetime.fromisoformat(value)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


async def auction_alert(guild, now):
    active = await db.get_active_auction(guild)
    if not active:
        return None
    enabled = (await db.get_config(guild, "auction_enabled") or "true").lower() == "true"
    try:
        end = deadline(active["ends_at"])
    except (ValueError, TypeError):
        return active, "Invalid closing time · check the auction", []
    if enabled and end > now + timedelta(hours=24):
        return None
    bids = await db.get_auction_bids(active["id"])
    if not enabled:
        status = "Auction automation is disabled"
    elif end <= now:
        status = "Closing time passed · check settlement"
    else:
        status = f"Closes {discord.utils.format_dt(end, 'R')}"
    return active, f"{status} · {len(bids):,} bids", bids


def auction_detail(i, page, active, status, bids):
    embed = discord.Embed(title=f"Reserve auction #{active['id']}", colour=discord.Colour.gold(),
                          description=f"**{active['blocks_offered']:,}** blocks offered · {status}")
    lines = [f"{n}. {clip(discord.utils.escape_markdown(b['land_name']), 60)} · {b['bid_amount']:,} ems"
             for n, b in enumerate(bids[:10], 1)]
    embed.add_field(name="Top bids", value="\n".join(lines) or "No bids yet.", inline=False)
    embed.set_footer(text="Check /auction status before using /auction end or /auction cancel.")
    return embed, ReportView(i, attention_card, page, 1, selection=("auction", active["id"]))


class AttentionView(ReportView):
    async def navigate(self, interaction, page, selection):
        if selection is None:
            return await super().navigate(interaction, page, selection)
        if await self.interaction_check(interaction):
            await open_private(interaction, partial(attention_card, page=page, selection=selection))


async def attention_card(interaction, page=1, selection=None):
    guild, reader = interaction.guild_id, interaction.user.id
    admin = interaction.permissions.administrator
    if selection is not None:
        kind, number = selection
        if kind in ("review", "revise"):
            return await submission_screen(interaction, selection=number, review=kind == "review",
                                           detail_back=partial(attention_card, page=page))
        if kind == "ledger":
            return await ledger_report(interaction, 1, number)
        if kind == "creation":
            return await receipt_card(interaction, choice=number)
        if kind == "queue":
            card = await staff_screen(interaction, screen="queue")
            return card["embed"], card["view"]
    staff = await _is_staff(interaction)
    offers = await weekly.offers(guild, owner=None if staff else reader)
    now = bank.now()
    items = []
    for row in offers:
        own = row["owner_id"] == reader
        expires = deadline(row["approved_at"]) + timedelta(days=7) if row["approved_at"] else None
        if not own and (not expires or expires > now + timedelta(hours=48)):
            continue
        key = ("offer" if own else "expiring", row["id"])
        if selection == key:
            if own:
                card = offer_card(interaction.guild, row)
            else:
                card = await staff_screen(interaction, screen="profile", land_id=row["land_id"])
            return card["embed"], card["view"]
        label = "Weekly offer" if own else "Offer expiring"
        detail = f"{row['chunks_requested']:,} banners"
        if expires:
            detail += f" · expires {discord.utils.format_dt(expires, 'R')}"
        if not own:
            detail += f" · owner <@{row['owner_id']}>"
        items.append((key, f"{label} · {row['land_name']}", detail))
    if staff:
        auction = await auction_alert(guild, now)
        if auction:
            active, status, bids = auction
            key = ("auction", active["id"])
            if selection == key:
                return auction_detail(interaction, page, active, status, bids)
            items.append((key, f"Reserve auction #{active['id']}", status))
    for row in await deeds.returned_for(guild, reader):
        items.append((("revise", row["id"]), f"Revise deed #{row['id']} · {row['title']}", "Read the reviewer's note"))
    for row in await deeds.pending_for_review(guild, reader, admin=admin):
        items.append((("review", row["id"]), f"Review deed #{row['id']} · {row['title']}", "Awaiting your decision"))
    if staff:
        pending = await db.get_all_pending_requests(guild)
        if pending:
            items.append((("queue", 0), f"Claim queue · {len(pending):,} pending",
                          "Automatic weekly allocation · open for optional review"))
        for land in await db.get_all_ledger_status(guild):
            work = []
            if land["owner_id"] is not None and land["outstanding"] > 0:
                work.append(f"{land['outstanding']:,} awaiting delivery")
            due = land["payments"].get("due_ems", 0)
            if admin and due > 0:
                work.append(f"{due:,} ems due")
            if work:
                items.append((("ledger", land["land_id"]), f"Settlement ledger · {land['land_name']}", " · ".join(work)))
        if admin:
            for purchase in await banner_store.pending_creations(guild, admin=admin):
                items.append((("creation", purchase["id"]), f"Banner creation · {purchase['land_name']}",
                              f"Purchase #{purchase['id']} · {purchase['pending']:,} still to create"))
    pages = max(1, (len(items) + 9) // 10)
    page = min(max(1, page), pages)
    rows = items[(page - 1) * 10:page * 10]
    lines = [f"**{discord.utils.escape_markdown(clip(title, 100))}**\n{summary}" for _, title, summary in rows]
    embed = discord.Embed(title="Needs my attention", description="\n\n".join(lines) or "You're all caught up.", colour=discord.Colour.teal())
    embed.set_footer(text=f"Page {page}/{pages} · Private to you")
    view = AttentionView(interaction, attention_card, page, pages, choices=[(key, title) for key, title, _ in rows],
                         prompt="Open an item")
    if staff:
        view.add_item(ScreenLink("Settlements", partial(staff_screen, screen="lands"), row=2))
        view.add_item(ScreenLink("Claim queue", partial(staff_screen, screen="queue"), row=2))
        view.add_item(ScreenLink("Claim banners", claim_banners, row=2))
        view.add_item(ScreenLink("Delivery ledger", partial(ledger_report, page=1, selection=None), row=2))
    return embed, view
