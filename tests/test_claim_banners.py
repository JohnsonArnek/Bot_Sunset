"""Private staff inventory and public purchase entry points."""

import asyncio

import discord

import bank_store as bank
import banner_account
import banner_pools as pools
import database as db
from cogs.attention import attention_card
from cogs.claim_banners import management, public_card
from cogs.reserve import ReserveCog
from screen_database import ScreenDatabase
from test_admin_panel import admin, button, posted
from test_start_panel import reader


class ClaimBanners(ScreenDatabase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await db.set_config(self.guild, "staff_role_id", "77")
        self.staff = reader(20, guild=self.guild, roles=(77,))
        self.land = await db.create_land(self.guild, "Hill", 10, 4)
        await db.update_reserve_blocks(self.guild, 6)
        await db.update_leftover_blocks(self.guild, 2)

    async def preview(self, label, amount):
        i = self.staff
        _, view = await management(i)
        await button(view, label).callback(i)
        form = i.response.send_modal.await_args.args[0]
        form.amount._value = amount
        await form.on_submit(i)
        return posted(i)["view"]

    async def test_counts_show_actual_protection_separate_from_minimum_and_auction(self):
        embed, view = await management(self.staff)
        self.assertIn("**8** in both pools", embed.description)
        self.assertIn("**5** for sale", embed.description)
        self.assertIn("**3** protected", embed.description)
        self.assertIn("56 ems", embed.fields[0].value)
        self.assertNotIn("Banner costs", [c.label for c in view.children])
        self.assertIn("Banner costs", [c.label for c in (await management(admin(guild=self.guild)))[1].children])
        await db.create_auction(self.guild, 4, bank.now().isoformat(), bank.now().isoformat())
        self.assertIn("more offered", str((await management(self.staff))[0].to_dict()))
        await db.update_reserve_blocks(self.guild, 1)
        low, controls = await management(self.staff)
        self.assertIn("**1** protected", low.description)
        self.assertIn("below minimum", low.fields[0].value)
        self.assertTrue(button(controls, "Free grant").disabled)
        self.assertTrue(button(controls, "Reserve → leftovers").disabled)
        self.assertFalse(button(controls, "Leftovers → reserve").disabled)

    async def test_signed_changes_set_and_cancel_without_booking_sales(self):
        i = self.staff
        before = await banner_account.statement(self.guild)
        review = await self.preview("Edit reserve", "+3")
        self.assertEqual((await pools.read(self.guild)).reserve, 6)
        await button(review, "Cancel").callback(i)
        self.assertEqual((await pools.read(self.guild)).reserve, 6)
        for label, amount in (("Edit reserve", "10"), ("Edit leftovers", "-1"), ("Protected minimum", "5")):
            review = await self.preview(label, amount)
            await button(review, "Confirm change").callback(i)
        self.assertEqual(await pools.read(self.guild), pools.Pools(self.guild, 10, 1, 5))
        self.assertEqual(await db.get_config(self.guild, "protected_min"), "5")
        self.assertEqual(await banner_account.statement(self.guild), before)
        self.assertEqual((await db.get_ledger_balance(self.land))["outstanding"], 0)

    async def test_move_is_atomic_and_cannot_spend_protected_or_missing_stock(self):
        stock = await pools.read(self.guild)
        review = await self.preview("Reserve → leftovers", "3")
        await button(review, "Confirm change").callback(self.staff)
        adjusted = await pools.read(self.guild)
        self.assertEqual(adjusted, pools.Pools(self.guild, 3, 5, 3))
        self.assertEqual(adjusted.total, stock.total)
        for action, amount in (("to_leftovers", 1), ("to_reserve", 6), ("to_reserve", 0),
                               ("leftovers", -1), ("reserve", pools.MAX_COUNT+1)):
            with self.assertRaises(ValueError):
                await pools.adjust(self.guild, action, amount)
        self.assertEqual(await pools.read(self.guild), adjusted)
        self.assertEqual(await pools.adjust(self.guild, "to_reserve", 3, expected=adjusted), stock)
        with self.assertRaises(ValueError):
            await pools.adjust(self.other_guild, "reserve", 12, expected=stock)
        self.assertEqual((await pools.read(self.other_guild)).total, 0)
        results = await asyncio.gather(*(pools.adjust(self.guild, "to_reserve", 1, expected=stock) for _ in range(2)),
                                       return_exceptions=True)
        self.assertEqual(sum(isinstance(r, ValueError) for r in results), 1)
        self.assertEqual(await pools.read(self.guild), pools.Pools(self.guild, 7, 1, 3))

    async def test_move_and_checkout_compete_for_last_unprotected_banner(self):
        stock = await pools.adjust(self.guild, "reserve", 4)
        move, purchase = await asyncio.gather(
            pools.adjust(self.guild, "to_leftovers", 1, expected=stock),
            bank.buy_claim(self.guild, 10, kind="reserve", request_id=77),
            return_exceptions=True,
        )
        if isinstance(move, ValueError):
            self.assertIn("stock changed", str(move))
            self.assertIsInstance(purchase, dict)
            sold = 1
        else:
            self.assertEqual(move, pools.Pools(self.guild, 3, 3, 3))
            self.assertIsInstance(purchase, ValueError)
            self.assertIn("protected", str(purchase))
            sold = 0
        self.assertEqual(await pools.read(self.guild), pools.Pools(self.guild, 3, 3-sold, 3))
        self.assertEqual((await db.get_ledger_balance(self.land))["outstanding"], sold)
        self.assertEqual((await db.get_land_by_id(self.land))["chunks"], 4+sold)

    async def test_purchase_invalidates_an_older_confirmation(self):
        review = await self.preview("Edit leftovers", "12")
        await bank.buy_claim(self.guild, 10, kind="leftover", request_id=1)
        await button(review, "Confirm change").callback(self.staff)
        self.assertIn("stock changed", posted(self.staff)["content"])
        self.assertEqual((await pools.read(self.guild)).leftovers, 1)
        embed = posted(self.staff)["embed"]
        self.assertIn("**7** in both pools", embed.description)
        self.assertIn("**1** awaiting delivery", str(embed.to_dict()))

    async def test_public_report_and_staff_entry_points_recheck_authority(self):
        owner = reader(10, guild=self.guild)
        _, view = await public_card(owner)
        await button(view, "Open privately").callback(owner)
        self.assertNotIn("Edit reserve", [c.label for c in posted(owner)["view"].children])
        await button(view, "Buy banners").callback(owner)
        self.assertEqual(set(posted(owner)["view"].offers), {"leftover", "reserve"})
        with self.assertRaises(PermissionError):
            await management(owner)
        _, staff = await attention_card(self.staff)
        await button(staff, "Claim banners").callback(self.staff)
        self.assertEqual(posted(self.staff)["embed"].title, "Claim banners")
        review = await self.preview("Edit reserve", "-1")
        await button(review, "Confirm change").callback(admin(actor=999, guild=self.guild))
        self.staff.user.roles = []
        await button(review, "Confirm change").callback(self.staff)
        self.assertIn("Only staff", self.staff.response.send_message.await_args.args[0])
        self.assertEqual((await pools.read(self.guild)).reserve, 6)

    async def test_private_stock_and_checkout_refresh_availability_and_ownership(self):
        owner = reader(10, guild=self.guild)
        _, public = await public_card(owner)
        visitor = reader(11, guild=self.guild)
        await button(public, "Open privately").callback(visitor)
        self.assertEqual([c.label for c in posted(visitor)["view"].children], ["Refresh"])
        await button(public, "Open privately").callback(owner)
        await pools.adjust(self.guild, "reserve", -1, relative=True)
        await button(posted(owner)["view"], "Refresh").callback(owner)
        self.assertIn("**7** in both pools", posted(owner)["embed"].description)
        await button(posted(owner)["view"], "Buy banners").callback(owner)
        card = posted(owner)
        self.assertIn("**2 available** · 56 ems each", card["embed"].fields[0].value)
        self.assertIn("**2 available**", card["embed"].fields[1].value)
        await pools.adjust(self.guild, "reserve", 3)
        await button(card["view"], "Refresh").callback(owner)
        card = posted(owner)
        self.assertIn("**0 available**", card["embed"].fields[0].value)
        self.assertNotIn("Buy reserve banner", [c.label for c in card["view"].children])
        self.assertEqual(set(card["view"].offers), {"leftover"})
        await pools.adjust(self.guild, "leftovers", 0)
        await button(card["view"], "Refresh").callback(owner)
        self.assertFalse(posted(owner)["view"].offers)
        await db.update_land_owner(self.land, 12)
        await button(posted(owner)["view"], "Refresh").callback(owner)
        self.assertIsNone(posted(owner)["view"])
        self.assertIn("current owner", posted(owner)["embed"].description)

    async def test_free_grant_is_scoped_confirmed_and_recorded_once(self):
        i = self.staff
        await db.create_land(self.other_guild, "Foreign", 42)
        _, view = await management(i)
        await button(view, "Free grant").callback(i)
        picker = next(c for c in posted(i)["view"].children if isinstance(c, discord.ui.Select))
        self.assertEqual([o.label for o in picker.options], ["Hill"])
        picker._values = [str(self.land)]
        await picker.callback(i)
        confirm = button(posted(i)["view"], "Confirm free grant")
        self.assertEqual((await pools.read(self.guild)).reserve, 6)
        await confirm.callback(i)
        await confirm.callback(i)
        self.assertEqual((await pools.read(self.guild)).reserve, 5)
        self.assertEqual((await db.get_land_by_id(self.land))["chunks"], 5)
        self.assertEqual((await banner_account.statement(self.guild))["sales"]["reduced"]["sold"], 1)

    async def test_original_reserve_commands_use_the_same_inventory(self):
        cog = ReserveCog(None)
        i = self.staff
        await cog.reserve_add.callback(cog, i, 1)
        await cog.leftover_add.callback(cog, i, 2)
        await cog.set_protected.callback(cog, i, 4)
        self.assertEqual(await pools.read(self.guild), pools.Pools(self.guild, 7, 4, 4))
        await cog.reserve_view.callback(cog, i)
        self.assertIn("**11** in both pools", i.followup.send.await_args.kwargs["embed"].description)


class ClaimBannersPostgres(ClaimBanners):
    postgres = True
