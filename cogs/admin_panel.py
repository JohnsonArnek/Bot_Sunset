"""Administrator launchpad and live slash command directory."""

import logging
from datetime import datetime, timezone
from functools import partial

import discord
from discord import app_commands
from discord.ext import commands

import database as db
import quest_submissions
from cogs import (attention, bank_screens, handbook_browser, honours, ledger, quest_browser,
                  quest_reviews, queue_cog, settlement_profile, war, war_plans)
from cogs.admin_actions import AdminScreen, authorized, costs_card, officials_card
from cogs.config import VALID_KEYS
from cogs.report_view import NO_MENTIONS, clip


log = logging.getLogger("claims-bot")


async def settings_card(interaction, *, choice=None):
    embed = discord.Embed(title="Server settings", colour=discord.Colour.teal(),
                          description="Choose a setting to see its current value and what it controls.")
    if choice is not None:
        if choice == "protected_min":
            value = (await db.get_reserve(interaction.guild_id))["protected_min"]
        else:
            value = await db.get_config(interaction.guild_id, choice)
        embed.description = VALID_KEYS[choice]
        embed.add_field(name=choice, value=clip(discord.utils.escape_markdown(str(value)) or "Unset", 1000), inline=False)
        embed.add_field(name="Change with", value=f"`/config set key:{choice}`", inline=False)
    options = [discord.SelectOption(label=k, value=k, description=clip(v, 100), default=k == choice)
               for k, v in VALID_KEYS.items()]
    view = AdminScreen(interaction)
    view.choices("Inspect a setting", options, settings_card)
    view.button("Refresh", partial(settings_card, choice=choice), row=1)
    view.button("Distribution", distribution_card, row=1)
    return embed, view


async def distribution_card(interaction, *, page=1):
    guild = interaction.guild_id
    mode = await db.get_config(guild, "claim_mode") or "weekly"
    paused = await db.get_config(guild, "rotation_paused")
    reserve = await db.get_reserve(guild)
    auction = await db.get_active_auction(guild)
    # The normal rotation command renumbers stored positions. Browsing should only read them.
    async with db.DBConnection() as conn:
        order = await conn.fetchall(
            "SELECT l.name FROM rotation_order r JOIN lands l ON l.id=r.land_id AND l.guild_id=r.guild_id "
            "WHERE r.guild_id=? ORDER BY r.position, r.land_id LIMIT 11 OFFSET ?", (guild, (page-1)*10))
    embed = discord.Embed(title="Banner distribution", colour=discord.Colour.teal(),
                          description=f"Claim mode · **{clip(discord.utils.escape_markdown(mode), 100)}**")
    available = max(0, reserve["total_blocks"] - reserve["protected_min"])
    embed.add_field(name="Reserve", value=f"**{available:,}** available · {reserve['total_blocks']:,} total"
                    f" · {reserve['protected_min']:,} protected\nNormal-price leftovers · **{reserve['leftover_blocks']:,}**",
                    inline=False)
    status = "No active auction."
    if auction:
        end = datetime.fromisoformat(auction["ends_at"]).astimezone(timezone.utc)
        status = f"#{auction['id']} · {auction['blocks_offered']:,} on offer · Ends {discord.utils.format_dt(end, 'R')}"
    embed.add_field(name="Auction", value=status, inline=False)
    lines = [f"{i}. {clip(discord.utils.escape_markdown(r['name']), 85)}"
             for i, r in enumerate(order[:10], (page-1)*10+1)]
    label = "Rotation order" + (" · Paused" if paused.lower() == "true" else "")
    embed.add_field(name=label, value="\n".join(lines) or "No settlements on this page.", inline=False)
    embed.set_footer(text=f"Rotation page {page} · /reserve · /auction · /rotation")
    view = AdminScreen(interaction)
    view.pages(distribution_card, page, len(order) > 10, row=0)
    view.button("Server settings", settings_card, row=1)
    return embed, view


async def queue_screen(interaction):
    return await queue_cog.queue_card(interaction.guild_id, private=True)


# Reuse screen builders so opening a shortcut never invokes a posting or mutation command.
SCREENS = {
    "Needs attention": attention.attention_card,
    "Claim queue": queue_screen,
    "Delivery ledger": partial(ledger.ledger_report, page=1, selection=None),
    "Settlements": partial(settlement_profile.directory_card, private=True),
    "Bank accounts": bank_screens.directory_card,
    "Banner costs": costs_card,
    "Open quests": quest_browser.render,
    "Officials": officials_card,
    "Military depots": partial(war.depot_report, page=1, selection=None),
    "Member management": partial(settlement_profile.directory_card, private=True, manage_rosters=True),
    "Treasury": partial(bank_screens.account_card, treasury=True),
    "Distribution": distribution_card,
    "Deed reviews": partial(quest_reviews.submission_screen, review=True, back=quest_browser.render),
    "Honours": honours.honours_card,
    "Transport": partial(war_plans.load_plan, location=None, route=war_plans.Route()),
    "Server settings": settings_card,
    "Handbooks": handbook_browser.render,
}
QUICK = (
    ("Needs attention", "Claim queue", "Delivery ledger"),
    ("Settlements", "Bank accounts", "Banner costs"),
    ("Open quests", "Officials", "Military depots"),
)
RELATED = {
    "admin": ("Needs attention", "Server settings", "Handbooks"),
    "acclimation": ("Officials", "Honours", "Deed reviews"),
    "auction": ("Distribution", "Treasury"),
    "bank": ("Bank accounts", "Treasury", "Banner costs"),
    "banner": ("Banner costs", "Delivery ledger", "Treasury"),
    "claim": ("Claim queue", "Settlements", "Distribution", "Banner costs"),
    "config": ("Server settings", "Distribution"),
    "land": ("Settlements", "Member management", "Bank accounts"),
    "ledger": ("Delivery ledger", "Banner costs", "Bank accounts"),
    "library": ("Settlements", "Handbooks"),
    "quest": ("Open quests", "Deed reviews", "Officials"),
    "queue": ("Claim queue", "Settlements"),
    "reserve": ("Distribution", "Banner costs"),
    "rotation": ("Distribution", "Server settings"),
    "sunset": ("Needs attention", "Handbooks", "Server settings"),
    "war": ("Military depots", "Transport"),
}


def command_groups(tree):
    groups = {}
    for command in sorted(tree.walk_commands(), key=lambda c: c.qualified_name):
        if isinstance(command, app_commands.Command):
            groups.setdefault(command.qualified_name.split()[0], []).append(command)
    return groups


async def open_private(interaction, render):
    await interaction.response.defer(ephemeral=True, thinking=True)
    try:
        card = await render(interaction)
        if isinstance(card, tuple):
            card = dict(embed=card[0], view=card[1])
    except (LookupError, PermissionError):
        card = dict(content="This screen is unavailable to you. Refresh the panel and try again.")
    except ValueError as exc:
        card = dict(content=str(exc))
    except Exception as exc:
        log.warning("Admin screen unavailable (%s)", type(exc).__name__)
        card = dict(content="Unable to load this screen. Try again from `/admin panel`.")
    card["allowed_mentions"] = NO_MENTIONS
    await interaction.edit_original_response(**card)


class Launch(discord.ui.Button):
    def __init__(self, label, row):
        super().__init__(label=label, row=row, style=discord.ButtonStyle.primary if row == 0 else discord.ButtonStyle.secondary)

    async def callback(self, interaction):
        if await self.view.interaction_check(interaction):
            await open_private(interaction, SCREENS[self.label])


class MoreScreens(discord.ui.Select):
    def __init__(self):
        quick = {name for row in QUICK for name in row}
        options = [discord.SelectOption(label=k, value=k) for k in SCREENS if k not in quick]
        super().__init__(placeholder="More screens · Treasury, reviews, settings…", row=3, options=options)

    async def callback(self, interaction):
        if not await self.view.interaction_check(interaction):
            return
        if not self.values or self.values[0] not in {opt.value for opt in self.options}:
            return await interaction.response.send_message("Choose a listed screen.", ephemeral=True)
        await open_private(interaction, SCREENS[self.values[0]])


async def dashboard(interaction):
    guild = interaction.guild_id
    embed = discord.Embed(title="Sunset · Administration", colour=discord.Colour.teal(),
                          description="Open a private screen below or browse commands by group.")
    try:
        pending = await db.get_all_pending_requests(guild)
        deeds = await quest_submissions.review_count(guild, interaction.user.id, admin=interaction.permissions.administrator)
        lands = await db.get_all_ledger_status(guild)
        delivery = sum(max(0, r["outstanding"]) for r in lands)
        cash = sum(r["payments"].get("due_ems", 0) for r in lands)
        embed.add_field(name="Claim queue", value=f"**{len(pending):,}** pending")
        embed.add_field(name="Deed reviews", value=f"**{deeds:,}** waiting")
        embed.add_field(name="Delivery ledger", value=f"**{delivery:,}** to deliver\n**{cash:,}** ems due")
    except Exception as exc:
        log.warning("Admin overview unavailable (%s)", type(exc).__name__)
        embed.add_field(name="Counts unavailable", value="Try Refresh or open a screen directly.", inline=False)
    return embed


async def panel_card(interaction, *, choice=None):
    groups = command_groups(interaction.client.tree)
    total = sum(len(items) for items in groups.values())
    view = AdminScreen(interaction)
    if choice is None:
        embed = await dashboard(interaction)
        for row, labels in enumerate(QUICK):
            for label in labels:
                view.add_item(Launch(label, row))
        view.button("Refresh", panel_card, row=2)
        view.add_item(MoreScreens())
    else:
        items = groups[choice]
        embed = discord.Embed(title=f"Commands · /{choice}", colour=discord.Colour.teal(),
                              description="Open a related screen below or type a command. Required inputs appear in brackets.")
        for item in items:
            required = " ".join(f"<{p.display_name}>" for p in item.parameters if p.required)
            embed.add_field(name=clip(f"/{item.qualified_name} {required}".rstrip(), 256), value=item.description, inline=False)
        for label in RELATED.get(choice, ("Handbooks",)):
            view.add_item(Launch(label, 0))
        view.button("Back to admin", panel_card, row=1)
    options = [discord.SelectOption(label=f"/{name} · {len(items)}", value=name, default=name == choice,
                                    description=clip(" · ".join(RELATED.get(name, ("Handbooks",))), 100))
               for name, items in groups.items()]
    view.choices(f"Browse {total} commands by group", options, panel_card, row=4)
    embed.set_footer(text=f"{total} commands · {len(groups)} groups · Expires after 10 minutes of inactivity · /admin panel")
    return embed, view


@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
class AdminCog(commands.GroupCog, name="admin", group_description="Private server administration"):
    @app_commands.command(name="panel", description="Open the private administrator dashboard and command directory")
    async def panel(self, interaction: discord.Interaction):
        if await authorized(interaction):
            await open_private(interaction, panel_card)


async def setup(bot: commands.Bot):
    await bot.add_cog(AdminCog())
