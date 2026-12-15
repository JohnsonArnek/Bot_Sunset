"""Settlement settings, private navigation and role-filtered attention items."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import discord

import bank_store as bank
import banner_store
import database as db
import handbook_store
from cogs import handbook_browser
from cogs.admin_actions import costs_card, receipt_card
from cogs.attention import attention_card
from cogs.settlement_admin import settings
from cogs.settlement_profile import delivery_card, directory_card, profile_card
from screen_database import ScreenDatabase
from test_admin_panel import admin, button, posted
from test_bank import AT, BankContract
from test_start_panel import reader


def labels(view):
    return [getattr(c, "label", None) for c in view.children]


def person(i, member=22):
    return SimpleNamespace(id=member, bot=False, guild=i.guild)


class SettlementWorkflows(ScreenDatabase):
    land = BankContract.land
    approval = BankContract.approval
    deposit = BankContract.deposit
    balance = BankContract.balance

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.enterContext(patch.object(bank, "now", return_value=AT))
        await db.set_config(self.guild, "staff_role_id", "77")
        self.staff = reader(20, guild=self.guild, roles=(77,))
        self.staff.guild.get_member = Mock(return_value=SimpleNamespace(bot=False))
        self.admin = admin(guild=self.guild)
        self.owner = reader(10, guild=self.guild)

    async def purchase(self, *, payment="manual"):
        land = await self.land(chunks=26)
        await self.approval(land)
        if payment == "bank":
            await self.deposit(37, land_name=land["name"])
        receipt = await bank.buy_claim(self.guild, 10, request_id=5, payment=payment)
        return land, receipt["operation_id"]

    async def test_empty_directory_create_preview_and_duplicate_guards(self):
        i = self.staff
        self.assertIsNone((await directory_card(reader(guild=self.guild)))["view"])
        view = (await directory_card(i, private=True))["view"]
        await button(view, "Create settlement").callback(i)
        picker = i.followup.send.await_args.kwargs["view"].children[0]
        self.assertTrue(i.followup.send.await_args.kwargs["ephemeral"])
        picker._values = [person(i)]
        await picker.callback(i)
        form = i.response.send_modal.await_args.args[0]
        form.name._value, form.chunks._value = "Coppercross", "18"
        await form.on_submit(i)
        self.assertIsNone(await db.get_land_by_owner(self.guild, 22))
        await button(posted(i)["view"], "Confirm").callback(i)
        self.assertEqual(posted(i)["embed"].title, "Coppercross")
        self.assertEqual((await db.get_land_by_owner(self.guild, 22))["chunks"], 18)
        with self.assertRaises(ValueError):
            await db.register_land(self.guild, "coppercross", 24, 0)
        with self.assertRaises(ValueError):
            await db.register_land(self.guild, "Another", 22, 0)
        await db.register_land(self.other_guild, "Coppercross", 22, 0)

    async def test_count_edits_require_live_staff_and_prevent_lost_updates(self):
        land, i = await self.land(), self.staff
        await db.add_member(land["id"], 32)
        async def change(label, amount):
            _, view = await settings(i, land_id=land["id"])
            await button(view, label).callback(i)
            form = i.response.send_modal.await_args.args[0]
            form.amount._value = amount
            await form.on_submit(i)
            return button(posted(i)["view"], "Confirm")
        update = await change("Adjust territory", "+5")
        self.assertIn("3 → 8", posted(i)["embed"].description)
        await db.update_land_chunks(land["id"], 9)
        await update.callback(i)
        self.assertIn("changed", posted(i)["content"])
        self.assertEqual((await db.get_land_by_id(land["id"]))["chunks"], 9)
        update = await change("Adjust population", "6")
        await update.callback(i)
        self.assertEqual(await db.get_member_count(land["id"]), 7)
        self.assertEqual(await db.get_members(land["id"]), [32])
        update = await change("Adjust population", "-2")
        i.user.roles = []
        await update.callback(i)
        self.assertIn("permission", posted(i)["content"])
        self.assertEqual(await db.get_member_count(land["id"]), 7)
        with self.assertRaises(ValueError):
            await db.revise_land(self.other_guild, 20, land, "chunks", 55, staff=True)

    async def test_transfer_moves_authority_without_moving_funds_or_creating_two_owners(self):
        land = await self.land()
        await self.deposit(60, land_name=land["name"])
        await db.add_member(land["id"], 22)
        await db.add_officer(land["id"], 22)
        i = self.owner
        i.guild.get_member = Mock(return_value=SimpleNamespace(bot=False))
        rotation = SimpleNamespace(refresh_allowed_reactors=AsyncMock())
        i.client.get_cog = Mock(return_value=rotation)
        _, view = await settings(i, land_id=land["id"])
        self.assertNotIn("Adjust territory", labels(view))
        await button(view, "Transfer ownership").callback(i)
        picker = posted(i)["view"].children[0]
        picker._values = [person(i)]
        await picker.callback(i)
        self.assertIsNone(await db.get_land_by_owner(self.guild, 22))
        await button(posted(i)["view"], "Confirm transfer").callback(i)
        self.assertEqual((await db.get_land_by_owner(self.guild, 22))["id"], land["id"])
        self.assertEqual(await self.balance(land_name=land["name"]), 60)
        self.assertFalse(await db.get_officers(land["id"]))
        self.assertFalse(await db.get_members(land["id"]))
        rotation.refresh_allowed_reactors.assert_awaited_once_with(self.guild)
        with self.assertRaises(ValueError):
            await settings(i, land_id=land["id"])
        with self.assertRaises(ValueError):
            await db.revise_land(self.guild, 900, land, "owner_id", 24, staff=True)
        results = await asyncio.gather(db.register_land(self.guild, "West", 32, 0),
                                       db.register_land(self.guild, "East", 32, 0), return_exceptions=True)
        self.assertEqual(sum(isinstance(r, ValueError) for r in results), 1)

    async def test_profile_delivery_and_history_obey_roles(self):
        land, number = await self.purchase()
        key = land["id"]
        i = self.staff
        profile = await profile_card(i, land_id=key, private=True)
        await button(profile["view"], "View delivery").callback(i)
        staff = i.followup.send.await_args.kwargs["view"]
        self.assertIn("Record delivery", labels(staff))
        self.assertNotIn(staff.collect, staff.children)
        self.assertNotIn("Banner purchases", labels(staff))
        owner = await delivery_card(self.owner, land_id=key)
        self.assertEqual(labels(owner["view"]), ["Delivery history"])
        await button(owner["view"], "Delivery history").callback(self.owner)
        self.assertIn("Delivery history", posted(self.owner)["embed"].title)
        admin_view = (await delivery_card(self.admin, land_id=key))["view"]
        self.assertIn(admin_view.collect, admin_view.children)
        await button(admin_view, "Banner purchases").callback(self.admin)
        self.assertIn("Test Keep", posted(self.admin)["embed"].title)
        self.assertEqual(posted(self.admin)["view"].children[0].options[0].value, str(number))
        await button(staff, "Add owed entry").callback(i)
        correction = i.response.send_modal.await_args.args[0]
        correction.quantity._value, correction.note._value = "2", "Correction"
        await correction.on_submit(i)
        self.assertEqual((await db.get_ledger_balance(key))["outstanding"], 3)
        self.assertEqual((await db.get_all_ledger_status(self.guild, key))[0]["payments"]["due_ems"], 37)
        i.user.roles = []
        with self.assertRaises(ValueError):
            await delivery_card(i, land_id=key)

    async def test_attention_separates_expiring_offers_queue_auction_and_personal_items(self):
        land = await self.land()
        req = await self.approval(land)
        now = bank.now()
        await self.approval(await self.land(owner=11, name="Other"), status="pending")
        async with db.DBConnection() as conn:
            await conn.execute("UPDATE claim_requests SET approved_at=? WHERE id=?",
                               ((now-timedelta(days=6)).isoformat(), req["id"]))
        auction = await db.create_auction(self.guild, 2, now.isoformat(), (now+timedelta(hours=12)).isoformat())
        i = self.staff
        embed, view = await attention_card(i)
        self.assertIn("Offer expiring", embed.description)
        self.assertIn("Claim queue · 1 pending", embed.description)
        self.assertIn("Reserve auction", embed.description)
        self.assertIn("Settlements", labels(view))
        await view.navigate(i, 1, ("queue", 0))
        self.assertFalse(view.is_finished())
        self.assertEqual(posted(i)["embed"].title, "Weekly claim queue")
        i.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
        _, selected = await attention_card(i, selection=("expiring", req["id"]))
        self.assertNotIn("Pay in person", labels(selected))
        self.assertIn("Reserve auction", (await attention_card(i, selection=("auction", auction)))[0].title)
        self.assertEqual((await attention_card(i, selection=("queue", 0)))[0].title, "Weekly claim queue")
        own, _ = await attention_card(self.owner)
        self.assertIn("Weekly offer", own.description)
        self.assertNotIn("Reserve auction", own.description)
        i.user.roles = []
        await button(view, "Settlements").callback(i)
        self.assertNotIn("embed", posted(i))
        self.assertIn("caught up", (await attention_card(i))[0].description)

    async def test_ordinary_auction_and_offer_stay_quiet_until_needed(self):
        land = await self.land()
        await self.approval(land)
        now = bank.now()
        async with db.DBConnection() as conn:
            await conn.execute("UPDATE claim_requests SET approved_at=? WHERE land_id=?", (now.isoformat(), land["id"]))
        await db.create_auction(self.guild, 1, now.isoformat(), (now+timedelta(days=3)).isoformat())
        staff, _ = await attention_card(self.staff)
        self.assertIn("caught up", staff.description)
        self.assertIn("Weekly offer", (await attention_card(self.owner))[0].description)
        await db.set_config(self.guild, "auction_enabled", "false")
        self.assertIn("automation is disabled", (await attention_card(self.staff))[0].description)

    async def test_handbook_shortcuts_follow_reader_permissions(self):
        await self.land()
        guides = [("citizens", "getting-started", "Needs my attention"),
                  ("civil", "registering-settlements", "Registered settlements"),
                  ("civil", "approving-claim-requests", "Weekly claim queue"),
                  ("civil", "civil-settings-and-ledger", "Banner ledger"),
                  ("settlements", "tracking-deliveries", "Banner ledger")]
        await handbook_store.import_articles(self.guild, [
            dict(book=book, slug=slug, title=slug, summary="Example", pages=["Example"]) for book, slug, _ in guides])
        for _, slug, title in guides:
            _, view = await handbook_browser.render(self.staff, slug=slug)
            await view.shortcut.callback(self.staff)
            card = self.staff.followup.send.await_args.kwargs
            self.assertTrue(card["ephemeral"])
            self.assertEqual(card["embed"].title, title)
        self.staff.user.roles = []
        await view.shortcut.callback(self.staff)
        self.assertNotIn("embed", self.staff.followup.send.await_args.kwargs)
        _, view = await handbook_browser.render(self.owner, slug="tracking-deliveries")
        await view.shortcut.callback(self.owner)
        self.assertEqual(labels(self.owner.followup.send.await_args.kwargs["view"]), ["Delivery history"])

    async def test_manual_creation_from_attention_is_confirmed_and_cannot_double_charge(self):
        land, number = await self.purchase()
        i = self.admin
        self.assertIn("Banner creation", (await attention_card(i))[0].description)
        self.assertNotIn("Banner creation", (await attention_card(self.staff))[0].description)
        with self.assertRaises(PermissionError):
            await attention_card(self.staff, selection=("creation", number))
        async def preview():
            _, receipt = await attention_card(i, selection=("creation", number))
            await button(receipt, "Record creation · cash received").callback(i)
            form = i.response.send_modal.await_args.args[0]
            form.quantity._value, form.note._value = "1", "Received at depot"
            await form.on_submit(i)
            self.assertIn("37 ems", posted(i)["embed"].description)
            return button(posted(i)["view"], "Confirm creation")
        first, stale = await preview(), await preview()
        self.assertTrue(await banner_store.pending_creations(self.guild, admin=True))
        await first.callback(i)
        self.assertIn("Delivery is unchanged", posted(i)["content"])
        self.assertFalse(await banner_store.pending_creations(self.guild, admin=True))
        self.assertEqual((await db.get_ledger_balance(land["id"]))["outstanding"], 1)
        i.id += 1
        await stale.callback(i)
        self.assertIn("changed", posted(i)["content"])
        self.assertEqual(len((await banner_store.show(self.guild, 900, number, admin=True))["history"]), 1)

    async def test_prepaid_creation_uses_treasury_and_keeps_delivery_open(self):
        land, number = await self.purchase(payment="bank")
        i = self.admin
        _, view = await receipt_card(i, choice=number, land_id=land["id"])
        self.assertNotIn("Record creation · cash received", labels(view))
        await button(view, "Record creation").callback(i)
        form = i.response.send_modal.await_args.args[0]
        form.quantity._value, form.note._value = "1", "Production"
        await form.on_submit(i)
        self.assertIn("Settlement bank **+0** · Treasury **-37**", posted(i)["embed"].description)
        await button(posted(i)["view"], "Confirm creation").callback(i)
        self.assertEqual(await self.balance(land_name=land["name"]), 0)
        self.assertEqual(await self.balance(treasury=True), 0)
        self.assertEqual((await db.get_ledger_balance(land["id"]))["outstanding"], 1)
        self.assertNotIn("Banner creation", (await attention_card(i))[0].description)
        with self.assertRaises(ValueError):
            await costs_card(admin(guild=self.other_guild), land_id=land["id"])


class SettlementWorkflowsPostgres(SettlementWorkflows):
    postgres = True
