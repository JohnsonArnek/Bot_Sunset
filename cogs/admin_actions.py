"""Private administrator controls for appointments and banner accounting."""

from functools import partial

import discord

import acclimation_store as officials
import banner_store
from cogs.acclimation_display import check_recipient
from cogs.banners import batch_text, payment_text
from cogs.ledger import ledger_report
from cogs.ledger_actions import SettlementSelection
from cogs.private_screen import Menu
from cogs.report_view import NO_MENTIONS, clip


async def authorized(interaction):
    if interaction.guild_id is not None and interaction.permissions.administrator:
        return True
    await interaction.response.send_message("Only server administrators can open this panel.",
                                            ephemeral=True, allowed_mentions=NO_MENTIONS)
    return False


class AdminScreen(Menu):
    async def interaction_check(self, interaction):
        return await super().interaction_check(interaction) and await authorized(interaction)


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


async def costs_card(interaction, *, page=1, land_id=None):
    if not interaction.permissions.administrator:
        raise PermissionError
    report = await banner_store.status(interaction.guild_id, interaction.user.id, admin=interaction.permissions.administrator,
                                       page=page, include_next=True, land_id=land_id)
    rows, totals = report["batches"], report["totals"]
    embed = discord.Embed(title="Banner costs", colour=discord.Colour.teal(), description=payment_text(report["payments"]))
    if land_id is not None and rows:
        embed.title = clip(f"Banner costs · {discord.utils.escape_markdown(rows[0]['land_name'])}", 256)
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
        view.choices("Open a purchase and its creation records", options, partial(receipt_card, page=page, land_id=land_id))
    else:
        embed.add_field(name="Purchases", value="No purchases on this page.", inline=False)
    view.pages(partial(costs_card, land_id=land_id), page, len(rows) > 3, row=1)
    embed.set_footer(text=f"Page {page} · Newest purchases first · Totals include all pages")
    return embed, view


async def receipt_card(interaction, *, choice, page=1, land_id=None):
    if not interaction.permissions.administrator:
        raise PermissionError
    row = await banner_store.show(interaction.guild_id, interaction.user.id, int(choice),
                                  admin=interaction.permissions.administrator)
    if land_id is not None and row["land_id"] != land_id:
        raise LookupError
    embed = discord.Embed(title="Banner receipt", description=batch_text(row), colour=discord.Colour.teal())
    for item in row["history"]:
        embed.add_field(name=f"Record #{item['operation_id']} · {item['blocks']:,} banners · {item['created_at'][:10]} UTC",
                        value=clip(f"<@{item['actor_id']}> · {item['physical_land_payment']:,} ems in cash\n"
                                   f"{discord.utils.escape_markdown(item['reason'])}", 900), inline=False)
    view = AdminScreen(interaction)
    reload = partial(receipt_card, choice=choice, page=page, land_id=land_id)
    if row["created"] < row["blocks"]:
        manual = row["payment"] == "manual" and row["sale_unit"] > 0
        view.add_item(RecordCreation(row, reload, "bank", manual))
        if manual and not row["prepaid_unit"]:
            view.add_item(RecordCreation(row, reload, "physical", manual))
    view.button("Back to purchases", partial(costs_card, page=page, land_id=land_id))
    view.button("Refresh", reload)
    if row["land_id"] is not None:
        target = SettlementSelection(row["land_id"], receipt_page=None, receipt_id=row["id"])
        view.button("Settlement ledger", partial(ledger_report, page=1, selection=target),
                    style=discord.ButtonStyle.primary)
    embed.set_footer(text="Up to three recent creation records · Delivery is tracked in the settlement ledger")
    return embed, view


class RecordCreation(discord.ui.Button):
    def __init__(self, purchase, back, payment, manual):
        label = "Record creation"
        if manual:
            label += " · cash received" if payment == "physical" else " · debit bank"
        super().__init__(label=label, row=1)
        self.purchase, self.back, self.payment = purchase, back, payment

    async def callback(self, interaction):
        if await self.view.interaction_check(interaction):
            await interaction.response.send_modal(CreationForm(self))


class CreationForm(discord.ui.Modal):
    quantity = discord.ui.TextInput(label="Banners actually created", default="1", max_length=10)
    note = discord.ui.TextInput(label="Creation note", max_length=250)

    def __init__(self, action):
        super().__init__(title=f"Create · purchase #{action.purchase['id']}", timeout=240)
        self.action = action

    async def on_submit(self, interaction):
        action, value = self.action, self.quantity.value.strip()
        row, reason = action.purchase, self.note.value.strip()
        limit = row["blocks"] - row["created"]
        if not value.isascii() or not value.isdecimal() or not 1 <= int(value) <= limit or not reason:
            return await interaction.response.send_message(f"Enter 1–{limit:,} banners and a creation note.", ephemeral=True)
        blocks = int(value)

        async def commit(i):
            receipt = await banner_store.create(i.guild_id, i.user.id, row["id"], blocks, reason,
                                                admin=i.permissions.administrator, request_id=i.id,
                                                land_payment=action.payment, expected_created=row["created"])
            return f"Recorded {blocks:,} created · {receipt['total']:,} ems destroyed. Delivery is unchanged."

        async def preview(i):
            land, treasury, cash, _ = banner_store.creation_amounts(row, blocks, action.payment)
            embed = discord.Embed(title=f"Confirm creation · purchase #{row['id']}", colour=discord.Colour.gold(),
                                  description=f"**{discord.utils.escape_markdown(row['land_name'])}** · {blocks:,} banners\n"
                                              f"**{blocks*row['unit_cost']:,} ems** will be destroyed. Delivery is unchanged.\n"
                                              f"Cash received **{cash:,} ems**\n"
                                              f"Settlement bank **{-land:+,}** · Treasury **{-treasury:+,}** ems\n"
                                              f"{discord.utils.escape_markdown(reason)}")
            view = AdminScreen(i)
            view.button("Confirm creation", action.back, commit=commit, style=discord.ButtonStyle.danger)
            view.button("Cancel", action.back)
            return embed, view

        await action.view.replace(interaction, preview)
