"""
Reserve cog — /reserve, /reserve add, /claim strategic
All commands are scoped per Discord server (guild).
"""

import discord
from discord import app_commands
from discord.ext import commands

import database as db
import banner_account
import banner_pools
from cogs.claim_banners import public_card
from cogs.land_members import is_staff as _is_staff
from cogs.report_view import NO_MENTIONS


class ReserveCog(commands.GroupCog, name="reserve"):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        super().__init__()

    @app_commands.command(name="view", description="View the current reserve status")
    @app_commands.guild_only()
    async def reserve_view(self, interaction: discord.Interaction):
        await interaction.response.defer()

        embed, view = await public_card(interaction)
        await interaction.followup.send(embed=embed, view=view, allowed_mentions=NO_MENTIONS)

    @app_commands.command(name="add", description="[Staff] Add or remove blocks from the reserve pool")
    @app_commands.describe(amount="Number of blocks to add (or negative to remove)")
    @app_commands.guild_only()
    async def reserve_add(self, interaction: discord.Interaction, amount: int):
        await interaction.response.defer()

        if not await _is_staff(interaction):
            return await interaction.followup.send("🔒 Staff only.", ephemeral=True)
        if amount == 0:
            return await interaction.followup.send("❌ Amount cannot be 0.", ephemeral=True)

        try:
            new_reserve = await banner_pools.adjust(interaction.guild_id, "reserve", amount, relative=True)
        except ValueError as exc:
            return await interaction.followup.send(str(exc), ephemeral=True)

        action_str = f"Added **{amount}** block(s) to" if amount > 0 else f"Removed **{abs(amount)}** block(s) from"
        embed = discord.Embed(
            title="✅ Reserve Updated",
            colour=discord.Colour.green() if amount > 0 else discord.Colour.orange(),
            description=f"{action_str} the reserve.",
        )
        embed.add_field(name="New Total", value=str(new_reserve.reserve), inline=True)
        embed.set_footer(text=f"Updated by {interaction.user.display_name}")
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="strategic", description="[Staff] Give a reserve block to a land for free")
    @app_commands.describe(land_name="Land to receive the block", reason="Reason for strategic distribution")
    @app_commands.guild_only()
    async def strategic(self, interaction: discord.Interaction, land_name: str, reason: str = "Strategic distribution"):
        await interaction.response.defer()

        if not await _is_staff(interaction):
            return await interaction.followup.send("🔒 Staff only.", ephemeral=True)

        land = await db.get_land_by_name(interaction.guild_id, land_name)
        if not land:
            return await interaction.followup.send(f"❌ Land **{land_name}** not found on this server.", ephemeral=True)

        try:
            new_chunks, remaining = await banner_account.strategic_grant(interaction.guild_id, land["id"],
                                                                        interaction.user.id, interaction.id)
        except ValueError as exc:
            return await interaction.followup.send(str(exc), ephemeral=True)

        embed = discord.Embed(
            title="🎯 Strategic Block Distributed",
            colour=discord.Colour.dark_gold(),
        )
        embed.add_field(name="Land", value=land["name"], inline=True)
        embed.add_field(name="New Chunks", value=str(new_chunks), inline=True)
        embed.add_field(name="Reserve Remaining", value=str(remaining), inline=True)
        embed.add_field(name="Reason", value=reason, inline=False)
        embed.set_footer(text=f"Distributed by {interaction.user.display_name}")
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="leftover_set", description="[Staff] Set the exact number of blocks in the Leftover Pool")
    @app_commands.describe(amount="New leftover block count")
    @app_commands.guild_only()
    async def leftover_set(self, interaction: discord.Interaction, amount: int):
        await interaction.response.defer()

        if not await _is_staff(interaction):
            return await interaction.followup.send("🔒 Staff only.", ephemeral=True)
        if amount < 0:
            return await interaction.followup.send("❌ Leftover blocks cannot be negative.", ephemeral=True)

        try:
            await banner_pools.adjust(interaction.guild_id, "leftovers", amount)
        except ValueError as exc:
            return await interaction.followup.send(str(exc), ephemeral=True)

        embed = discord.Embed(
            title="🛒 Leftover Pool Updated",
            colour=discord.Colour.green(),
            description=f"Set Leftover Pool to **{amount}** block(s).",
        )
        embed.set_footer(text=f"Updated by {interaction.user.display_name}")
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="leftover_add", description="[Staff] Add or remove blocks from the Leftover Pool")
    @app_commands.describe(amount="Amount to add (use negative number to remove, e.g. 2 or -1)")
    @app_commands.guild_only()
    async def leftover_add(self, interaction: discord.Interaction, amount: int):
        await interaction.response.defer()

        if not await _is_staff(interaction):
            return await interaction.followup.send("🔒 Staff only.", ephemeral=True)

        try:
            result = await banner_pools.adjust(interaction.guild_id, "leftovers", amount, relative=True)
        except ValueError as exc:
            return await interaction.followup.send(str(exc), ephemeral=True)
        new_total = result.leftovers
        current = new_total - amount

        change_str = f"+{amount}" if amount > 0 else str(amount)
        embed = discord.Embed(
            title="🛒 Leftover Pool Adjusted",
            colour=discord.Colour.green() if amount > 0 else discord.Colour.orange(),
        )
        embed.add_field(name="Adjustment", value=change_str, inline=True)
        embed.add_field(name="Old Leftovers", value=str(current), inline=True)
        embed.add_field(name="New Leftovers", value=str(new_total), inline=True)
        embed.set_footer(text=f"Adjusted by {interaction.user.display_name}")
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="set_protected", description="[Staff] Set the minimum protected reserve block count")
    @app_commands.describe(amount="Minimum protected reserve blocks not for sale (default 3)")
    @app_commands.guild_only()
    async def set_protected(self, interaction: discord.Interaction, amount: int):
        await interaction.response.defer()

        if not await _is_staff(interaction):
            return await interaction.followup.send("🔒 Staff only.", ephemeral=True)
        if amount < 0:
            return await interaction.followup.send("❌ Protected minimum cannot be negative.", ephemeral=True)

        try:
            await banner_pools.adjust(interaction.guild_id, "minimum", amount)
        except ValueError as exc:
            return await interaction.followup.send(str(exc), ephemeral=True)

        embed = discord.Embed(
            title="🛡️ Protected Reserve Updated",
            colour=discord.Colour.blue(),
            description=f"Set protected reserve minimum to **{amount}** block(s).",
        )
        embed.set_footer(text=f"Updated by {interaction.user.display_name}")
        await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(ReserveCog(bot))
