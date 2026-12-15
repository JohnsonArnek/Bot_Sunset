"""Reader-bound private menus with single-use navigation and confirmations."""

from functools import partial
import logging

import discord

from cogs.report_view import NO_MENTIONS


log = logging.getLogger("claims-bot")


class PrivateScreen(discord.ui.View):
    stale = "Open your own menu or use its latest controls."
    unavailable = "This item is no longer available."
    temporary = "This menu could not be loaded. Reopen it and check the latest status."

    def __init__(self, interaction):
        super().__init__(timeout=600)
        self.owner, self.guild, self.channel = interaction.user.id, interaction.guild_id, interaction.channel_id
        self.source = interaction
        self.busy = False

    async def interaction_check(self, interaction):
        if (interaction.user.id != self.owner or interaction.guild_id != self.guild or interaction.channel_id != self.channel
                or self.is_finished() or self.busy):
            await interaction.response.send_message(self.stale,
                                                   ephemeral=True, allowed_mentions=NO_MENTIONS)
            return False
        return True

    async def replace(self, interaction, render_next, *, commit=None):
        if not await self.interaction_check(interaction):
            return
        self.busy = True
        notice = next_view = None
        try:
            await interaction.response.defer()
            if commit:
                try:
                    notice = await commit(interaction)
                except ValueError as exc:
                    notice = str(exc)
            embed, next_view = await render_next(interaction)
            await interaction.edit_original_response(content=notice, embed=embed, view=next_view, allowed_mentions=NO_MENTIONS)
        except Exception as exc:
            if next_view:
                next_view.stop()
            message = self.unavailable if isinstance(exc, LookupError) else self.temporary
            if not isinstance(exc, LookupError):
                log.warning("Private screen unavailable (%s)", type(exc).__name__)
            if notice:
                message = f"{notice}\nReopen the menu for its latest status."
            try:
                await interaction.edit_original_response(content=message, embed=None, view=None, allowed_mentions=NO_MENTIONS)
            except (discord.HTTPException, OSError, TimeoutError):
                log.warning("Private screen update could not be displayed")
        finally:
            self.stop()

    async def on_timeout(self):
        self.stop()
        for item in self.children:
            item.disabled = True
        try:
            await self.source.edit_original_response(view=self)
        except (discord.HTTPException, OSError, TimeoutError):
            log.info("Expired private screen could not be updated")


class Menu(PrivateScreen):
    """Common navigation controls for private, reader-bound menus."""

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
        log.warning("Private screen unavailable (%s)", type(exc).__name__)
        card = dict(content="Unable to load this screen. Reopen the menu to try again.")
    card["allowed_mentions"] = NO_MENTIONS
    await interaction.edit_original_response(**card)


class ScreenLink(discord.ui.Button):
    """Open another private screen without consuming the current one."""

    def __init__(self, label, render, *, row=0):
        super().__init__(label=label, row=row)
        self.render = render

    async def callback(self, interaction):
        if await self.view.interaction_check(interaction):
            await open_private(interaction, self.render)
