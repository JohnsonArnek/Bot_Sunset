"""Resolve a handbook shortcut against the current reader's server records."""

from functools import partial

import database as db
import weekly_claims as weekly
from cogs.bank_screens import account_card
from cogs.land_members import member_card
from cogs.ledger import ledger_report
from cogs.report_view import NO_MENTIONS
from cogs.settlement_profile import delivery_card, directory_card, profile_card
from cogs.weekly_offers import send_offer_cards


async def send_card(interaction, render):
    card = await render(interaction)
    if isinstance(card, tuple):
        card = dict(embed=card[0], view=card[1])
    card["allowed_mentions"] = NO_MENTIONS
    await interaction.followup.send(**card, ephemeral=True)


async def resolve_shortcut(interaction, book, slug, books):
    """Reading an article checks availability. Only invoking its callback opens the screen."""
    if book not in books:
        return None
    if (book, slug) == ("citizens", "getting-started"):
        from cogs.attention import attention_card
        return "Needs my attention", partial(send_card, render=attention_card)
    if book == "civil":
        from cogs.attention import staff_screen
        if slug == "registering-settlements":
            return "Settlements", partial(send_card, render=partial(staff_screen, screen="lands"))
        if slug == "approving-claim-requests":
            return "Claim queue", partial(send_card, render=partial(staff_screen, screen="queue"))
        if slug == "reserve-and-weekly-distribution":
            from cogs.claim_banners import management
            return "Claim banners", partial(send_card, render=management)
        if slug == "civil-settings-and-ledger":
            return "Delivery ledger", partial(send_card, render=partial(ledger_report, page=1, selection=None))
    if (book, slug) == ("settlements", "tracking-deliveries"):
        if "civil" in books:
            return "Delivery ledger", partial(send_card, render=partial(ledger_report, page=1, selection=None))
        land = await db.get_land_for_user(interaction.guild_id, interaction.user.id, include_officers=True)
        if land and (land["owner_id"] == interaction.user.id or
                     await db.is_officer(land["id"], interaction.user.id)):
            return "View delivery", partial(send_card, render=partial(delivery_card, land_id=land["id"]))
        return "Settlements", partial(send_card, render=partial(directory_card, private=True))
    if book == "admin" and interaction.permissions.administrator:
        # The dashboard itself opens the handbook browser.
        from cogs.admin_panel import SCREENS, panel_card
        screen = {"appointing-officials": "Officials", "creating-claim-banners": "Banner costs",
                  "administering-the-bank": "Bank accounts"}.get(slug)
        if screen:
            return screen, partial(send_card, render=SCREENS[screen])
        if slug in ("bot-maintenance", "handbook-access"):
            return "Admin panel", partial(send_card, render=panel_card)
    if (book, slug) == ("citizens", "personal-banking"):
        return "My account", partial(send_card, render=account_card)
    if (book, slug) == ("settlements", "managing-settlement-members"):
        if "civil" in books:  # Configured staff or Discord administrators.
            roster = partial(directory_card, private=True, manage_rosters=True)
        else:
            land = await db.get_land_by_owner(interaction.guild_id, interaction.user.id)
            if not land:
                return None
            profile = partial(profile_card, land_id=land["id"], private=True)
            roster = partial(member_card, land_id=land["id"], back=profile)
        return "Manage roster", partial(send_card, render=roster)
    if (book, slug) == ("settlements", "buying-settlement-blocks"):
        offers = await weekly.offers(interaction.guild_id, owner=interaction.user.id)
        if offers:
            return "Review my offer", partial(send_offer_cards, rows=offers)
    return None
