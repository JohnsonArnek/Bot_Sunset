"""Settlement settings and registration. Changes are private until explicitly confirmed."""

from functools import partial
import logging

import discord

import database as db
import models
from cogs.acclimation_display import check_recipient
from cogs.land_members import is_staff
from cogs.private_screen import Menu
from cogs.report_view import clip


LABELS = {"chunks": "Territory in chunks", "bonus_members": "Additional residents", "owner_id": "Owner"}


def name_of(land):
    return clip(discord.utils.escape_markdown(land["name"]), 160)


async def refresh_rotation(interaction):
    rotation = interaction.client.get_cog("rotation")
    if rotation:
        try:
            await rotation.refresh_allowed_reactors(interaction.guild_id)
        except Exception:
            logging.getLogger(__name__).exception("Could not refresh rotation access after transfer")
            return " Refresh the current rotation offer with `/rotation resend`."
    return ""


async def access(i, land_id):
    land = await db.get_land_by_id(land_id) if land_id is not None else None
    if land_id is not None and (not land or land["guild_id"] != i.guild_id):
        raise ValueError("This settlement is no longer registered here.")
    staff = await is_staff(i)
    if not staff and (not land or land["owner_id"] != i.user.id):
        raise ValueError("Only staff or the current settlement owner can manage these settings.")
    return land, staff


async def profile(i, *, land_id):
    from cogs.settlement_profile import profile_card
    card = await profile_card(i, land_id=land_id, private=True)
    return card["embed"], card["view"]


async def settings(i, *, land_id=None):
    land, staff = await access(i, land_id)
    view = Menu(i)
    if land is None:
        embed = discord.Embed(title="Create settlement", colour=discord.Colour.teal(),
                              description="Choose the owner, enter a name and starting territory, then review the details.")
        view.add_item(OwnerPicker(None))
        return embed, view
    count = await db.get_member_count(land_id)
    bonus = land["bonus_members"] or 0
    embed = discord.Embed(title=f"Settlement settings · {name_of(land)}", colour=discord.Colour.teal(),
                          description=f"Owned by <@{land['owner_id']}> · **{land['chunks']:,}** chunks\n"
                                      f"**{count:,}** residents · {count-bonus:,} registered + {bonus:,} additional")
    if staff:
        view.add_item(CountButton("Adjust territory", land, "chunks"))
        view.add_item(CountButton("Adjust population", land, "bonus_members"))
    view.button("Transfer ownership", partial(transfer, land=land))
    view.button("Back to settlement", partial(profile, land_id=land_id), row=1)
    return embed, view


async def transfer(i, *, land):
    current, _ = await access(i, land["id"])
    view = Menu(i)
    view.add_item(OwnerPicker(current))
    view.button("Cancel", partial(settings, land_id=current["id"]), row=1)
    return discord.Embed(title=f"Transfer · {name_of(current)}",
                         description="Choose a new owner. Their authority includes offers, the bank and the roster."), view


class OwnerPicker(discord.ui.UserSelect):
    def __init__(self, land):
        super().__init__(placeholder="Choose a new owner", row=0)
        self.land = land

    async def callback(self, interaction):
        if not await self.view.interaction_check(interaction):
            return
        user = self.values[0]
        if user.bot or getattr(user, "guild", None) != interaction.guild:
            return await interaction.response.send_message("Choose a player on this server.", ephemeral=True)
        if self.land:
            await self.view.replace(interaction, partial(preview, land=self.land, field="owner_id", target=user.id))
        else:
            await interaction.response.send_modal(Register(self.view, user.id))


class Register(discord.ui.Modal, title="Create settlement"):
    name = discord.ui.TextInput(label="Settlement name", max_length=100)
    chunks = discord.ui.TextInput(label="Starting chunks", default="0", max_length=10)

    def __init__(self, source, owner):
        super().__init__(timeout=240)
        self.source, self.owner = source, owner

    async def on_submit(self, interaction):
        name, chunks = self.name.value.strip(), self.chunks.value.strip()
        if not name or not chunks.isascii() or not chunks.isdecimal() or int(chunks) > 2_147_483_647:
            return await interaction.response.send_message("Enter a name and a valid nonnegative chunk count.", ephemeral=True)
        await self.source.replace(interaction, partial(preview, land=None, field="owner_id",
                                                       target=self.owner, name=name, chunks=int(chunks)))


class CountButton(discord.ui.Button):
    def __init__(self, label, land, field):
        super().__init__(label=label, row=0)
        self.land, self.field = land, field

    async def callback(self, interaction):
        if await self.view.interaction_check(interaction):
            await interaction.response.send_modal(CountForm(self.view, self.land, self.field))


class CountForm(discord.ui.Modal):
    def __init__(self, source, land, field):
        super().__init__(title=LABELS[field], timeout=240)
        self.source, self.land, self.field = source, land, field
        self.amount = discord.ui.TextInput(label=f"Current {land[field] or 0} · total or signed change",
                                           placeholder="20 sets the count, +3 adds, -2 subtracts", max_length=11)
        self.add_item(self.amount)

    async def on_submit(self, interaction):
        value = self.amount.value.strip()
        relative = value.startswith(("+", "-"))
        if not value.isascii() or not (value[1:] if relative else value).isdecimal():
            return await interaction.response.send_message("Enter a whole number, +amount or -amount.", ephemeral=True)
        target = int(value) + ((self.land[self.field] or 0) if relative else 0)
        if not 0 <= target <= 2_147_483_647:
            return await interaction.response.send_message("The result must be between 0 and 2,147,483,647.", ephemeral=True)
        await self.source.replace(interaction, partial(preview, land=self.land, field=self.field, target=target))


async def preview(i, *, land, field, target, name=None, chunks=None):
    view = Menu(i)
    land_id = land["id"] if land else None
    cancel = partial(settings, land_id=land_id)
    current, staff = await access(i, land_id)
    if land and (land["owner_id"] != current["owner_id"] or land[field] != current[field]):
        raise ValueError("This settlement changed. Reopen its settings.")
    if not staff and field != "owner_id":
        raise ValueError("Only staff can adjust settlement counts.")
    if not land:
        title = "Create settlement"
        detail = f"**{discord.utils.escape_markdown(name)}** · {chunks:,} chunks\nOwner · <@{target}>"
    else:
        title = f"Review changes · {name_of(land)}"
        if field == "owner_id":
            detail = (f"Owner · <@{land[field]}> → <@{target}>\nThe new owner controls this settlement's bank, "
                      "offers and roster. Its balance, history and obligations stay with the settlement.")
        else:
            detail = f"{LABELS[field]} · **{land[field] or 0:,} → {target:,}**"
            if field == "chunks":
                full = await db.get_full_block_cost(i.guild_id)
                detail += f"\nNormal banner price · {models.block_price(land[field], full):,} → {models.block_price(target, full):,} ems"
            else:
                detail += "\nOnly the manual count changes. The Discord roster stays the same."

    async def commit(click):
        if field == "owner_id":
            await check_recipient(click.guild, target)
        allowed = await is_staff(click)
        if land is None:
            if not allowed:
                raise ValueError("Only staff can register settlements.")
            view.saved = await db.register_land(click.guild_id, name, target, chunks)
            return f"Registered **{name_of(view.saved)}**."
        view.saved = await db.revise_land(click.guild_id, click.user.id, land, field, target, staff=allowed)
        notice = f"Updated {LABELS[field].lower()} for **{name_of(land)}**."
        if field == "owner_id":
            notice += await refresh_rotation(click)
        return notice

    async def result(click):
        if view.saved:
            return await profile(click, land_id=view.saved["id"])
        return discord.Embed(title="No changes saved", description="Reopen the settlement to review the current details."), None

    view.saved = None
    view.button("Confirm transfer" if land and field == "owner_id" else "Confirm", result, commit=commit,
                style=discord.ButtonStyle.danger if land and field == "owner_id" else discord.ButtonStyle.success)
    view.button("Cancel", cancel, row=0)
    return discord.Embed(title=title, description=detail, colour=discord.Colour.gold()), view
