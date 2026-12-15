"""Verify the admin panel against the registered Discord tree and disposable SQLite data."""

import tempfile
import unittest
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import discord
from discord import app_commands
from discord.ext import commands

import acclimation_store as officials
import bank_store
import banner_store
import bot as entry
import database as db
import handbook_store
from cogs import admin_actions as actions
from cogs import admin_panel as panel
from test_bank import BankContract
from test_start_panel import reader


def admin(actor=900, guild=100):
    i = reader(actor, guild=guild)
    i.permissions.administrator = True
    i.guild.get_member = Mock(return_value=SimpleNamespace(bot=False, display_name="Test member"))
    return i


def button(view, label):
    return next(b for b in view.children if getattr(b, "label", None) == label)


def posted(i):
    return i.edit_original_response.await_args.kwargs


class AdminTests(unittest.IsolatedAsyncioTestCase):
    guild = 100
    land = BankContract.land
    approval = BankContract.approval

    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(db, "IS_POSTGRES", False))
        self.enterContext(patch.object(db, "DB_PATH", str(Path(temp.name) / "admin.db")))
        await db.init_db()

    async def test_registered_groups_and_all_private_shortcuts(self):
        client = commands.Bot(command_prefix="!", intents=discord.Intents.default())
        async with client:
            # Register the real cogs without discord.py reloading modules other tests patch.
            for extension in entry.EXTENSIONS:
                await import_module(extension).setup(client)
            group = client.tree.get_command("admin")
            self.assertTrue(group.guild_only)
            self.assertTrue(group.default_permissions.administrator)
            i = admin()
            i.client = client
            await group.get_command("panel").callback(client.get_cog("admin"), i)
            i.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
            home = posted(i)["view"]
            groups = panel.command_groups(client.tree)
            self.assertEqual(set(groups), set(panel.RELATED))
            self.assertEqual(sum(map(len, groups.values())),
                             sum(isinstance(c, app_commands.Command) for c in client.tree.walk_commands()))
            picker = next(c for c in home.children if c.row == 4)
            self.assertEqual(set(groups), {option.value for option in picker.options})
            for group_name, items in groups.items():
                embed, view = await panel.panel_card(i, choice=group_name)
                self.assertLessEqual(len(embed), 6000)
                self.assertEqual(len(items), len(embed.fields))
                for item, field in zip(items, embed.fields):
                    self.assertTrue(field.name.startswith("/" + item.qualified_name))
                self.assertTrue(set(panel.RELATED[group_name]) <= panel.SCREENS.keys())
                self.assertLessEqual(len(view.to_components()), 5)
            await self.land()
            more = next(c for c in home.children if c.row == 3)
            shortcuts = {c.label: c for c in home.children if isinstance(c, discord.ui.Button) and c.label != "Refresh"}
            self.assertEqual(set(shortcuts) | {o.value for o in more.options}, set(panel.SCREENS))
            for label in panel.SCREENS:
                with self.subTest(screen=label):
                    click = admin()
                    click.client = client
                    more._values = [label]
                    await shortcuts.get(label, more).callback(click)
                    click.response.defer.assert_awaited_once_with(ephemeral=True, thinking=True)
                    self.assertIsInstance(posted(click).get("embed"), discord.Embed, posted(click).get("content"))
                    self.assertFalse(posted(click)["allowed_mentions"].everyone)
                    self.assertFalse(home.is_finished())
            picker._values = ["land"]
            await picker.callback(i)
            self.assertIn("/land", posted(i)["embed"].title)
            self.assertTrue(home.is_finished())
            await button(posted(i)["view"], "Back to admin").callback(i)
            self.assertIn("Administration", posted(i)["embed"].title)

    async def test_admin_only_even_after_opening(self):
        await db.set_config(100, "staff_role_id", "77")
        for denied in (reader(10, roles=(77,)), admin(guild=None)):
            await panel.AdminCog.panel.callback(None, denied)
            self.assertTrue(denied.response.send_message.await_args.kwargs["ephemeral"])
            denied.response.defer.assert_not_awaited()
        i = admin()
        home = actions.AdminScreen(i)
        home.add_item(panel.Launch("Bank accounts", 0))
        _, confirmation = await actions.confirm_card(i, member=22, old="", rank="hand")
        for denied in (reader(900), admin(901), admin(guild=101), reader(900, channel=Mock(id=42))):
            await home.children[0].callback(denied)
            await button(confirmation, "Confirm Hand").callback(denied)
            self.assertEqual(denied.response.send_message.await_count, 2)
            denied.response.defer.assert_not_awaited()
        self.assertFalse(await officials.officials(100))

    async def test_appointments_preview_concurrency_and_departed_member(self):
        i = admin()
        _, view = await actions.officials_card(i)
        picker = next(c for c in view.children if isinstance(c, discord.ui.UserSelect))
        picker._values = [SimpleNamespace(id=22, guild=i.guild, bot=False)]
        await picker.callback(i)
        await button(posted(i)["view"], "Appoint Hand").callback(i)
        self.assertFalse(await officials.officials(100))
        await button(posted(i)["view"], "Confirm Hand").callback(i)
        self.assertEqual((await officials.officials(100))[0]["rank"], "hand")
        _, stale = await actions.confirm_card(i, member=22, old="hand", rank="dismissed")
        await officials.appoint(100, 901, 22, "tribune", admin=True)
        await button(stale, "Confirm dismissal").callback(i)
        self.assertIn("changed", posted(i)["content"])
        self.assertEqual((await officials.officials(100))[0]["rank"], "tribune")
        i.guild.get_member.return_value = None
        _, view = await actions.officials_card(i)
        saved = next(c for c in view.children if c.row == 1)
        saved._values = ["22"]
        await saved.callback(i)
        await button(posted(i)["view"], "Dismiss").callback(i)
        await button(posted(i)["view"], "Confirm dismissal").callback(i)
        self.assertFalse(await officials.officials(100))
        await button(posted(i)["view"], "History").callback(i)
        self.assertIn("Dismissed", posted(i)["embed"].description)

    async def test_costs_drill_down_and_ledger_without_charging(self):
        i = admin()
        land = await self.land(chunks=26)
        await self.approval(land)
        receipt = await bank_store.buy_claim(100, 10, request_id=5)
        await self.approval(await self.land(owner=11, name="Sunrise"), status="pending")
        summary = await panel.dashboard(i)
        self.assertIn("**1** pending", summary.fields[0].value)
        self.assertIn("**37** ems due", summary.fields[2].value)
        embed, view = await actions.costs_card(i)
        self.assertIn("37 ems", embed.description)
        select = next(c for c in view.children if isinstance(c, discord.ui.Select))
        select._values = [str(receipt["operation_id"])]
        await select.callback(i)
        self.assertIn("Test Keep", posted(i)["embed"].description)
        await button(posted(i)["view"], "Settlement ledger").callback(i)
        self.assertIn("Test Keep", posted(i)["embed"].title)
        self.assertIn("**37** ems due", (await panel.dashboard(i)).fields[2].value)
        self.assertNotIn("Test Keep", str((await actions.costs_card(admin(guild=101)))[0].to_dict()))

    async def test_settings_only_show_supported_keys_and_totals_failure_is_recoverable(self):
        i = admin()
        await db.set_config(100, "hidden", "private")
        _, view = await panel.settings_card(i)
        select = view.children[0]
        self.assertNotIn("hidden", [o.value for o in select.options])
        select._values = ["full_block_cost"]
        await select.callback(i)
        self.assertEqual(posted(i)["embed"].fields[0].value, "37")
        with patch.object(db, "get_all_pending_requests", side_effect=RuntimeError("private")):
            embed = await panel.dashboard(i)
        self.assertIn("Counts unavailable", embed.fields[0].name)
        self.assertNotIn("private", embed.fields[0].value)

    async def test_receipt_link_finds_older_page_and_never_switches_a_paid_receipt(self):
        i = admin()
        await self.approval(await self.land(chunks=26))
        first = await bank_store.buy_claim(100, 10, request_id=5)
        purchase_id = first["operation_id"]
        await db.update_reserve_blocks(100, 13)
        for request_id in range(20, 30):
            await bank_store.buy_claim(100, 10, kind="reserve", request_id=request_id)
        _, view = await actions.costs_card(i)
        for _ in range(3):
            await button(view, "Next").callback(i)
            view = posted(i)["view"]
        self.assertTrue(button(view, "Next").disabled)
        picker = next(c for c in view.children if isinstance(c, discord.ui.Select))
        self.assertEqual(picker.options[-1].value, str(purchase_id))
        picker._values = [str(purchase_id)]
        await picker.callback(i)
        await button(posted(i)["view"], "Settlement ledger").callback(i)
        ledger = posted(i)["view"]
        self.assertEqual(ledger.selection.receipt_page, 2)
        self.assertEqual(ledger.purchase["id"], purchase_id)
        _, receipt = await actions.receipt_card(i, choice=purchase_id, page=4)
        await banner_store.create(100, 900, purchase_id, 1, "Paid", admin=True, request_id=80, land_payment="physical")
        await button(receipt, "Settlement ledger").callback(i)
        ledger = posted(i)["view"]
        self.assertIsNone(ledger.purchase)
        self.assertNotIn(ledger.collect, ledger.children)
        self.assertNotIn(ledger.pickup, ledger.children)
        self.assertIn("No cash is collectible", str(posted(i)["embed"].to_dict()))

    async def test_admin_handbook_shortcuts_recheck_live_access(self):
        i = admin()
        client = commands.Bot(command_prefix="!", intents=discord.Intents.default())
        async with client:
            await panel.setup(client)
            i.client = client
            labels = {"bot-maintenance": "Admin panel", "creating-claim-banners": "Banner costs",
                      "appointing-officials": "Officials", "administering-the-bank": "Bank accounts"}
            await handbook_store.import_articles(100, [
                dict(book="admin", slug=slug, title=label, summary="Example", pages=["Example"])
                for slug, label in labels.items()])
            for slug, label in labels.items():
                _, view = await panel.handbook_browser.render(i, slug=slug)
                self.assertEqual(view.shortcut.label, label)
                await view.shortcut.callback(i)
                response = i.followup.send.await_args.kwargs
                self.assertTrue(response["ephemeral"])
                self.assertIsInstance(response["embed"], discord.Embed)
            i.permissions.administrator = False
            await view.shortcut.callback(i)
            self.assertNotIn("embed", i.followup.send.await_args.kwargs)
