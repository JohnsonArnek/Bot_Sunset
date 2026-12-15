"""Private administrator controls for appointments and banner accounting."""

from functools import partial

import discord

import acclimation_store as officials
import banner_store
from cogs.acclimation_display import check_recipient
from cogs.banners import batch_text, payment_text
from cogs.ledger import ledger_report
from cogs.ledger_actions import SettlementSelection
from cogs.private_screen import PrivateScreen
from cogs.report_view import NO_MENTIONS, clip


async def authorized(interaction):
    if interaction.guild_id is not None and interaction.permissions.administrator:
        return True
    await interaction.response.send_message("Only server administrators can open this panel.",
                                            ephemeral=True, allowed_mentions=NO_MENTIONS)
    return False


class AdminScreen(PrivateScreen):
    async def interaction_check(self, interaction):
        return await super().interaction_check(interaction) and await authorized(interaction)

    def button(self, label, render, *, row=0, style=discord.ButtonStyle.secondary, commit=None, disabled=False):
        button = discord.ui.Button(label=label, style=style, row=row, disabled=disabled)

        async def navigate(interaction):
            await self.replace(interaction, render, commit=commit)

        button.callback = navigate
        self.add_item(button)

    def choices(self, prompt, options, render, *, row=0):
        select = discord.ui.Select(placeholder=prompt, options=options, row=row)
        allowed = {opt.value for opt in options}

        async def navigate(interaction):
            if not select.values or select.values[0] not in allowed:
                return await interaction.response.send_message("Choose a listed option.", ephemeral=True)
            await self.replace(interaction, partial(render, choice=select.values[0]))

        select.callback = navigate
        self.add_item(select)

    def pages(self, render, page, more, *, row):
        self.button("Previous", partial(render, page=page-1), row=row, disabled=page <= 1)
        self.button("Refresh", partial(render, page=page), row=row)
        self.button("Next", partial(render, page=page+1), row=row, disabled=not more)


class PickMember(discord.ui.UserSelect):
    def __init__(self):
        super().__init__(placeholder="Choose a member to appoint or manage", row=0)

    async def callback(self, interaction):
        if not await self.view.interaction_check(interaction):
            return
        member = self.values[0]
        if member.bot or getattr(member, "guild", None) != interaction.guild:
            return await interaction.response.send_message("Choose a player from this server.", ephemeral=True)
        await self.view.replace(interaction, partial(member_card, choice=member.id))


async def officials_card(interaction, *, history=False, page=1):
    fetch = officials.appointments if history else officials.officials
    rows = await fetch(interaction.guild_id, page, include_next=True)
    view = AdminScreen(interaction)
    embed = discord.Embed(title="Appointment history" if history else "Hands and Tribunes",
                          colour=discord.Colour.teal())
    by = "actor_id" if history else "appointed_by"
    embed.description = "\n".join(
        f"<@{r['user_id']}> · **{r['rank'].title()}** · by <@{r[by]}> · {r['created_at'][:10]}"
        for r in rows[:10]) or "No appointments on this page."
    if not history:
        view.add_item(PickMember())
        if rows:
            # Stored IDs also let an administrator dismiss someone who has left Discord.
            options = []
            for r in rows[:10]:
                member = interaction.guild.get_member(r["user_id"])
                name = member.display_name if member else str(r["user_id"])
                options.append(discord.SelectOption(label=clip(f"{r['rank'].title()} · {name}", 100),
                                                    value=str(r["user_id"]), description=str(r["user_id"])))
            view.choices("Manage a listed official", options, member_card, row=1)
    view.pages(partial(officials_card, history=history), page, len(rows) > 10, row=2)
    view.button("Current officials" if history else "History", partial(officials_card, history=not history), row=2)
    embed.set_footer(text=f"Page {page} · Acclimation appointments · UTC")
    return embed, view


async def member_card(interaction, *, choice):
    member = int(choice)
    old = (await officials.profile(interaction.guild_id, member))["rank"] or ""
    embed = discord.Embed(title="Manage appointment", colour=discord.Colour.teal(),
                          description=f"<@{member}> · {old.title() or 'No appointment'}\n\n"
                                      "**Hand** · Unlimited awards and quest management\n"
                                      "**Tribune** · One Acclimation per UTC day")
    view = AdminScreen(interaction)
    for rank in ("hand", "tribune", "dismissed"):
        if rank == old or (rank == "dismissed" and not old):
            continue
        label = "Dismiss" if rank == "dismissed" else f"Appoint {rank.title()}"
        view.button(label, partial(confirm_card, member=member, old=old, rank=rank))
    view.button("Back to officials", officials_card, row=1)
    return embed, view


async def confirm_card(interaction, *, member, old, rank):
    async def commit(i):
        if rank != "dismissed":
            await check_recipient(i.guild, member)
        await officials.appoint(i.guild_id, i.user.id, member, rank, admin=i.permissions.administrator, expected_rank=old)
        return f"Updated <@{member}> · {rank.title()}."

    target = "No appointment" if rank == "dismissed" else rank.title()
    embed = discord.Embed(title="Confirm appointment change", colour=discord.Colour.gold(),
                          description=f"<@{member}> (`{member}`)\n{old.title() or 'No appointment'} → **{target}**")
    view = AdminScreen(interaction)
    view.button("Confirm dismissal" if rank == "dismissed" else f"Confirm {target}", officials_card, commit=commit,
                style=discord.ButtonStyle.danger if rank == "dismissed" else discord.ButtonStyle.success)
    view.button("Cancel", partial(member_card, choice=member))
    return embed, view


async def costs_card(interaction, *, page=1):
    report = await banner_store.status(interaction.guild_id, interaction.user.id, admin=interaction.permissions.administrator,
                                       page=page, include_next=True)
    rows, totals = report["batches"], report["totals"]
    embed = discord.Embed(title="Banner costs", colour=discord.Colour.teal(), description=payment_text(report["payments"]))
    embed.add_field(name=f"Still to fund · {totals['pending']:,} banners · {totals['total']:,} ems",
                    value=f"Land share **{totals['land_share']:,}** ({totals['prepaid']:,} prepaid) · "
                          f"Central subsidies **{totals['central_share']:,}**\n"
                          f"Premiums due **{totals['premium_due']:,}** · Destroyed **{totals['destroyed']:,}** ems", inline=False)
    view = AdminScreen(interaction)
    options = []
    for row in rows[:3]:
        title = f"#{row['id']} · {row['land_name']}"
        remaining = row["blocks"] - row["created"]
        label = f"{remaining:,} of {row['blocks']:,} pending creation"
        options.append(discord.SelectOption(label=clip(title, 100), description=label, value=str(row["id"])))
        embed.add_field(name=clip(discord.utils.escape_markdown(title), 240),
                        value=f"{label} · {row['sale_unit']:,} ems each · {row['payment'] if row['sale_unit'] else 'free'}",
                        inline=False)
    if options:
        view.choices("Open a purchase and its creation records", options, partial(receipt_card, page=page))
    else:
        embed.add_field(name="Purchases", value="No purchases on this page.", inline=False)
    view.pages(costs_card, page, len(rows) > 3, row=1)
    embed.set_footer(text=f"Page {page} · Newest purchases first · Totals include all pages")
    return embed, view


async def receipt_card(interaction, *, choice, page):
    row = await banner_store.show(interaction.guild_id, interaction.user.id, int(choice),
                                  admin=interaction.permissions.administrator)
    embed = discord.Embed(title="Banner receipt", description=batch_text(row), colour=discord.Colour.teal())
    for item in row["history"]:
        embed.add_field(name=f"Record #{item['operation_id']} · {item['blocks']:,} banners · {item['created_at'][:10]} UTC",
                        value=clip(f"<@{item['actor_id']}> · {item['physical_land_payment']:,} ems in cash\n"
                                   f"{discord.utils.escape_markdown(item['reason'])}", 900), inline=False)
    if row["created"] < row["blocks"]:
        embed.add_field(name="Record creation", value=f"`/banner create purchase_id:{row['id']}`", inline=False)
    view = AdminScreen(interaction)
    view.button("Back to purchases", partial(costs_card, page=page))
    view.button("Refresh", partial(receipt_card, choice=choice, page=page))
    if row["land_id"] is not None:
        target = SettlementSelection(row["land_id"], receipt_page=None, receipt_id=row["id"])
        view.button("Settlement ledger", partial(ledger_report, page=1, selection=target),
                    style=discord.ButtonStyle.primary)
    embed.set_footer(text="Up to three recent creation records · Delivery is tracked in the settlement ledger")
    return embed, view
