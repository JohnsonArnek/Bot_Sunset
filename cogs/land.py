"""
Land cog — /land create, /land info, /land list, /land member_add, /land member_remove, /land set_chunks
All commands are scoped per Discord server (guild).
"""

import discord
from discord import app_commands
from discord.ext import commands

import database as db
from cogs.land_members import apply_change, is_staff as _is_staff
from cogs.report_view import NO_MENTIONS
from cogs.settlement_admin import refresh_rotation
from cogs.settlement_profile import directory_card, profile_card


class LandCog(commands.GroupCog, name="land"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        super().__init__()

    @app_commands.command(name="create", description="[Staff] Create a new land")
    @app_commands.describe(name="Name for the land", owner="Discord member owning this land", chunks="Starting chunk count (default 0)")
    @app_commands.guild_only()
    async def land_create(self, interaction: discord.Interaction, name: str, owner: discord.Member, chunks: int = 0):
        await interaction.response.defer()

        if not await _is_staff(interaction):
            return await interaction.followup.send("🔒 Staff only.", ephemeral=True)

        if chunks < 0:
            return await interaction.followup.send("❌ Chunks cannot be negative.", ephemeral=True)

        existing = await db.get_land_by_owner(interaction.guild_id, owner.id)
        if existing:
            return await interaction.followup.send(
                f"❌ {owner.mention} already owns **{existing['name']}** on this server.", ephemeral=True
            )
        name_check = await db.get_land_by_name(interaction.guild_id, name)
        if name_check:
            return await interaction.followup.send(
                f"❌ A land named **{name}** already exists on this server.", ephemeral=True
            )

        try:
            land_id = (await db.register_land(interaction.guild_id, name, owner.id, chunks))["id"]
        except ValueError as exc:
            return await interaction.followup.send(str(exc), ephemeral=True)
        embed = discord.Embed(title="🏰 Land Created", colour=discord.Colour.green())
        embed.add_field(name="Name", value=name, inline=True)
        embed.add_field(name="Owner", value=owner.mention, inline=True)
        embed.add_field(name="Chunks", value=str(chunks), inline=True)
        embed.set_footer(text=f"Land ID: {land_id}")
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="info", description="View info about a land")
    @app_commands.describe(name="Land name (leave empty for yours)")
    @app_commands.guild_only()
    async def land_info(self, interaction: discord.Interaction, name: str = None):
        await interaction.response.defer()

        land = await db.get_land_by_name(interaction.guild_id, name) if name else await db.get_land_for_user(interaction.guild_id, interaction.user.id)
        if not land:
            return await interaction.followup.send("❌ Land not found on this server.", ephemeral=True)

        try:
            card = await profile_card(interaction, land_id=land["id"])
        except ValueError as exc:
            return await interaction.followup.send(str(exc), ephemeral=True)
        await interaction.followup.send(**card, allowed_mentions=NO_MENTIONS)

    @app_commands.command(name="list", description="Browse registered settlements and open their profiles")
    @app_commands.guild_only()
    async def land_list(self, interaction: discord.Interaction):
        await interaction.response.defer()
        await interaction.followup.send(**await directory_card(interaction), allowed_mentions=NO_MENTIONS)

    @app_commands.command(name="member_add", description="Add a member to a land (Staff can specify land_name)")
    @app_commands.describe(user="The user to add", land_name="Target land name (Staff only; default: your land)")
    @app_commands.guild_only()
    async def member_add(self, interaction: discord.Interaction, user: discord.Member, land_name: str = None):
        await self.change_roster(interaction, user, land_name, "add")

    @app_commands.command(name="member_remove", description="Remove a member from a land (Staff can specify land_name)")
    @app_commands.describe(user="The user to remove", land_name="Target land name (Staff only; default: your land)")
    @app_commands.guild_only()
    async def member_remove(self, interaction: discord.Interaction, user: discord.Member, land_name: str = None):
        await self.change_roster(interaction, user, land_name, "remove")

    @app_commands.command(name="officer_add", description="Designate an officer for a land (Staff can specify land_name)")
    @app_commands.describe(user="The user to appoint as officer", land_name="Target land name (Staff only; default: your land)")
    @app_commands.guild_only()
    async def officer_add(self, interaction: discord.Interaction, user: discord.Member, land_name: str = None):
        await self.change_roster(interaction, user, land_name, "promote")

    async def change_roster(self, interaction, user, land_name, action):
        await interaction.response.defer()
        if land_name:
            if not await _is_staff(interaction):
                return await interaction.followup.send("🔒 Only staff can specify a land_name for other lands.", ephemeral=True)
            land = await db.get_land_by_name(interaction.guild_id, land_name)
            if not land:
                return await interaction.followup.send("Land not found on this server.", ephemeral=True)
        else:
            land = await db.get_land_by_owner(interaction.guild_id, interaction.user.id)
            if not land:
                return await interaction.followup.send("You must own a settlement or specify land_name as staff.", ephemeral=True)
        try:
            receipt = await apply_change(interaction, land["id"], user.id, action)
        except ValueError as exc:
            return await interaction.followup.send(str(exc), ephemeral=True, allowed_mentions=NO_MENTIONS)
        await interaction.followup.send(embed=receipt, allowed_mentions=NO_MENTIONS)

    @app_commands.command(name="officer_remove", description="Remove an officer from a land (Staff can specify land_name)")
    @app_commands.describe(user="The officer to remove", land_name="Target land name (Staff only; default: your land)")
    @app_commands.guild_only()
    async def officer_remove(self, interaction: discord.Interaction, user: discord.Member, land_name: str = None):
        await interaction.response.defer()

        if land_name:
            if not await _is_staff(interaction):
                return await interaction.followup.send("🔒 Only staff can specify a land_name for other lands.", ephemeral=True)
            land = await db.get_land_by_name(interaction.guild_id, land_name)
            if not land:
                return await interaction.followup.send(f"❌ Land **{land_name}** not found on this server.", ephemeral=True)
        else:
            land = await db.get_land_by_owner(interaction.guild_id, interaction.user.id)
            if not land:
                return await interaction.followup.send("❌ You must be a land owner on this server (or specify land_name if Staff).", ephemeral=True)

        removed = await db.remove_officer(land["id"], user.id)
        if not removed:
            return await interaction.followup.send(f"❌ {user.mention} is not an officer of **{land['name']}**.", ephemeral=True)

        embed = discord.Embed(
            title="🛡️ Officer Removed",
            description=f"{user.mention} is no longer an officer of **{land['name']}**.",
            colour=discord.Colour.orange(),
        )
        embed.set_footer(text=f"Removed by {interaction.user.display_name}")
        await interaction.followup.send(embed=embed)

        # Refresh live rotation reactors so the removed officer can no longer react
        rotation_cog = self.bot.get_cog("rotation")
        if rotation_cog:
            await rotation_cog.refresh_allowed_reactors(interaction.guild_id)

    @app_commands.command(name="set_chunks", description="[Staff] Set a land's chunk count manually")
    @app_commands.describe(land_name="Name of the land", chunks="New chunk count")
    @app_commands.guild_only()
    async def set_chunks(self, interaction: discord.Interaction, land_name: str, chunks: int):
        await interaction.response.defer()

        if not await _is_staff(interaction):
            return await interaction.followup.send("🔒 Staff only.", ephemeral=True)

        if chunks < 0:
            return await interaction.followup.send("❌ Chunks cannot be negative.", ephemeral=True)

        land = await db.get_land_by_name(interaction.guild_id, land_name)
        if not land:
            return await interaction.followup.send(f"❌ Land **{land_name}** not found on this server.", ephemeral=True)

        old_chunks = land["chunks"]
        await db.update_land_chunks(land["id"], chunks)

        embed = discord.Embed(title="⚙️ Land Chunks Updated", colour=discord.Colour.orange())
        embed.add_field(name="Land", value=land["name"], inline=True)
        embed.add_field(name="Old Chunks", value=str(old_chunks), inline=True)
        embed.add_field(name="New Chunks", value=str(chunks), inline=True)
        embed.set_footer(text=f"Updated by {interaction.user.display_name}")
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="add_chunks", description="[Staff] Increase or decrease a land's chunk count by X")
    @app_commands.describe(land_name="Name of the land", amount="Amount to add (use negative number to decrease, e.g. 3 or -2)")
    @app_commands.guild_only()
    async def add_chunks(self, interaction: discord.Interaction, land_name: str, amount: int):
        await interaction.response.defer()

        if not await _is_staff(interaction):
            return await interaction.followup.send("🔒 Staff only.", ephemeral=True)

        land = await db.get_land_by_name(interaction.guild_id, land_name)
        if not land:
            return await interaction.followup.send(f"❌ Land **{land_name}** not found on this server.", ephemeral=True)

        old_chunks = land["chunks"]
        new_chunks = await db.add_land_chunks(land["id"], amount)

        change_str = f"+{amount}" if amount > 0 else str(amount)
        embed = discord.Embed(
            title="⚙️ Land Chunks Adjusted",
            colour=discord.Colour.blue() if amount > 0 else discord.Colour.orange()
        )
        embed.add_field(name="Land", value=land["name"], inline=True)
        embed.add_field(name="Adjustment", value=change_str, inline=True)
        embed.add_field(name="Old Chunks", value=str(old_chunks), inline=True)
        embed.add_field(name="New Chunks", value=str(new_chunks), inline=True)
        embed.set_footer(text=f"Adjusted by {interaction.user.display_name}")
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="add_member_count", description="[Staff] Increase/decrease a land's manual member count (for non-Discord users)")
    @app_commands.describe(land_name="Name of the land", amount="Amount to add (use negative number to decrease, e.g. 2 or -1)")
    @app_commands.guild_only()
    async def add_member_count(self, interaction: discord.Interaction, land_name: str, amount: int):
        await interaction.response.defer()

        if not await _is_staff(interaction):
            return await interaction.followup.send("🔒 Staff only.", ephemeral=True)

        land = await db.get_land_by_name(interaction.guild_id, land_name)
        if not land:
            return await interaction.followup.send(f"❌ Land **{land_name}** not found on this server.", ephemeral=True)

        old_bonus = land.get("bonus_members", 0) if "bonus_members" in land and land["bonus_members"] else 0
        new_bonus = max(0, old_bonus + amount)
        await db.update_bonus_members(land["id"], new_bonus)

        total_members = await db.get_member_count(land["id"])

        change_str = f"+{amount}" if amount > 0 else str(amount)
        embed = discord.Embed(
            title="👥 Manual Member Count Adjusted",
            colour=discord.Colour.green() if amount > 0 else discord.Colour.orange()
        )
        embed.add_field(name="Land", value=land["name"], inline=True)
        embed.add_field(name="Adjustment", value=change_str, inline=True)
        embed.add_field(name="Manual Bonus Members", value=str(new_bonus), inline=True)
        embed.add_field(name="Total Member Count", value=f"**{total_members}** (+2 queue score each)", inline=False)
        embed.set_footer(text=f"Adjusted by {interaction.user.display_name}")
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="set_owner", description="[Staff/Owner] Change or transfer the leader/owner of a land")
    @app_commands.describe(land_name="Name of the land", new_owner="Discord member who will be the new owner")
    @app_commands.guild_only()
    async def land_set_owner(self, interaction: discord.Interaction, land_name: str, new_owner: discord.Member):
        await interaction.response.defer()

        land = await db.get_land_by_name(interaction.guild_id, land_name)
        if not land:
            return await interaction.followup.send(f"❌ Land **{land_name}** not found on this server.", ephemeral=True)

        is_staff = await _is_staff(interaction)
        if not is_staff and interaction.user.id != land["owner_id"]:
            return await interaction.followup.send("🔒 Staff or current land owner only.", ephemeral=True)

        if new_owner.id == land["owner_id"]:
            return await interaction.followup.send(f"❌ {new_owner.mention} is already the owner of **{land['name']}**.", ephemeral=True)

        existing = await db.get_land_by_owner(interaction.guild_id, new_owner.id)
        if existing and existing["id"] != land["id"]:
            return await interaction.followup.send(
                f"❌ {new_owner.mention} already owns **{existing['name']}** on this server.", ephemeral=True
            )

        old_owner_id = land["owner_id"]
        try:
            await db.revise_land(interaction.guild_id, interaction.user.id, land, "owner_id", new_owner.id,
                                 staff=is_staff)
        except ValueError as exc:
            return await interaction.followup.send(str(exc), ephemeral=True)
        warning = await refresh_rotation(interaction)

        embed = discord.Embed(title="👑 Land Ownership Transferred", colour=discord.Colour.purple())
        embed.add_field(name="Land", value=land["name"], inline=True)
        embed.add_field(name="Previous Owner", value=f"<@{old_owner_id}>", inline=True)
        embed.add_field(name="New Owner", value=new_owner.mention, inline=True)
        embed.set_footer(text=f"Transferred by {interaction.user.display_name}{warning}")
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="delete", description="[Staff] Delete a registered land")
    @app_commands.describe(land_name="Name of the land to delete")
    @app_commands.guild_only()
    async def land_delete(self, interaction: discord.Interaction, land_name: str):
        await interaction.response.defer()

        if not await _is_staff(interaction):
            return await interaction.followup.send("🔒 Staff only.", ephemeral=True)

        land = await db.get_land_by_name(interaction.guild_id, land_name)
        if not land:
            return await interaction.followup.send(f"❌ Land **{land_name}** not found on this server.", ephemeral=True)

        # Remove from rotation first (renumbers remaining positions properly)
        await db.remove_from_rotation(interaction.guild_id, land["id"])
        await db.delete_land(land["id"])

        embed = discord.Embed(title="🗑️ Land Deleted", colour=discord.Colour.red())
        embed.add_field(name="Name", value=land["name"], inline=True)
        embed.add_field(name="Owner", value=f"<@{land['owner_id']}>", inline=True)
        embed.add_field(name="Chunks Had", value=str(land["chunks"]), inline=True)
        embed.set_footer(text=f"Deleted by {interaction.user.display_name}")
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(LandCog(bot))
