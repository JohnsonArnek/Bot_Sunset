import asyncio
import json
from datetime import timedelta
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import database as db
import bank_store as bank
import banner_store as banners
import banner_account as public
from cogs.bank import BankCog
from cogs.banners import BannerCog
from cogs.ledger import LedgerCog, cash_receipt_choices, land_status, ledger_report, settlement_choices
from test_bank import AT, BankContract, interaction


class BannerContract:
    land = BankContract.land
    approval = BankContract.approval
    deposit = BankContract.deposit
    balance = BankContract.balance
    state = BankContract.state

    async def purchase(self, *, chunks=3, blocks=1, payment="manual", funds=0):
        land = await self.land(chunks=chunks)
        await self.approval(land,blocks=blocks)
        if funds:
            await self.deposit(funds,land_name="Test Keep")
        receipt = await bank.buy_claim(self.guild,10,request_id=2,payment=payment)
        return land,receipt

    async def create(self, receipt, *, blocks=1, request_id=10, land_payment="bank"):
        return await banners.create(self.guild,900,receipt["operation_id"],blocks,"Crafted and counted",
                                    admin=True,request_id=request_id,land_payment=land_payment)

    async def totals(self):
        return (await banners.status(self.guild,900,admin=True))["totals"]

    async def handover(self, receipt, blocks=1, request_id=10):
        return await banners.create(self.guild,900,receipt["operation_id"],blocks,"Cash received",admin=True,
                                    request_id=request_id,land_payment="physical",delivery_land_id=receipt["land_id"])

    async def test_cash_receipt_is_scoped_to_selected_land_and_retries(self):
        land, receipt = await self.purchase(chunks=26)
        other = await self.land(owner=20,name="Elsewhere")
        await self.approval(other)
        other_receipt = await bank.buy_claim(self.guild,20,request_id=3)
        choices = await banners.unpaid_receipts(self.guild,"TEST KEEP","",admin=True)
        self.assertEqual(choices,[dict(id=receipt["operation_id"],unpaid=1,sale_unit=37)])
        self.assertFalse(await banners.unpaid_receipts(self.guild+1,"Test Keep","",admin=True))
        self.assertFalse(await banners.unpaid_receipts(self.guild,"Test Keep","",admin=False))
        for purchase,wrong_land in ((other_receipt,land),(receipt,other)):
            with self.assertRaisesRegex(ValueError,"different settlement"):
                await banners.create(self.guild,900,purchase["operation_id"],1,"Cash received",admin=True,
                                     request_id=10,land_payment="physical",delivery_land_id=wrong_land["id"])
        await self.handover(receipt)
        with self.assertRaisesRegex(ValueError,"different transaction"):
            await banners.create(self.guild,900,receipt["operation_id"],1,"Cash received",admin=True,
                                 request_id=10,land_payment="physical",delivery_land_id=other["id"])
        self.assertFalse(await banners.unpaid_receipts(self.guild,"Test Keep","",admin=True))
        self.assertEqual((await db.get_ledger_balance(other["id"]))["outstanding"],1)

    async def test_ledger_buttons_reject_stale_partial_exchanges(self):
        land, r = await self.purchase(chunks=26,blocks=3)
        current, = await db.get_all_ledger_status(self.guild,land["id"])
        revision = current["ledger_revision"]
        await db.add_ledger_delivered(land["id"],self.guild,1,expected_revision=revision)
        with self.assertRaisesRegex(ValueError,"ledger has changed"):
            await db.add_ledger_delivered(land["id"],self.guild,1,expected_revision=revision)
        with self.assertRaisesRegex(ValueError,"ledger has changed"):
            await banners.create(self.guild,900,r["operation_id"],1,"Collected",admin=True,request_id=31,
                                 land_payment="physical",delivery_land_id=land["id"],expected_revision=revision)
        args = (self.guild,900,r["operation_id"],1,"Collected")
        await banners.create(*args,admin=True,request_id=32,land_payment="physical",expected_created=0)
        with self.assertRaisesRegex(ValueError,"purchase has changed"):
            await banners.create(*args,admin=True,request_id=33,land_payment="physical",expected_created=0)
        current, = await db.get_all_ledger_status(self.guild,land["id"])
        self.assertEqual((current["outstanding"],current["payments"]["due_ems"]),(2,74))

    async def test_ledger_cash_buttons_follow_actual_delivery_capacity(self):
        land, old = await self.purchase(chunks=26)
        await db.add_ledger_delivered(land["id"],self.guild,1)
        await db.update_reserve_blocks(self.guild,4)
        reserve = await bank.buy_claim(self.guild,10,request_id=3,kind="reserve")
        current, = await db.get_all_ledger_status(self.guild,land["id"])
        receipts, selected, limit, _, _ = await banners.ledger_receipts(self.guild,current,1,old["operation_id"])
        self.assertEqual((len(receipts),selected["id"],limit),(2,old["operation_id"],0))
        _, selected, limit, _, _ = await banners.ledger_receipts(self.guild,current,1,reserve["operation_id"])
        self.assertEqual((selected["sale_unit"],limit),(56,1))

    async def remove_delivery_link_from_receipt(self, purchase_id):
        # Simulate a checkout stored before the bot linked receipts to obligations.
        async with bank.write(self.guild) as conn:
            op = await conn.fetchone(f"SELECT receipt FROM {bank.table('operations')} WHERE guild_id=? AND id=?",
                                     (self.guild,purchase_id))
            old = json.loads(op["receipt"])
            del old["owed_entry_id"]
            await conn.execute(f"UPDATE {bank.table('operations')} SET receipt=? WHERE guild_id=? AND id=?",
                               (json.dumps(old),self.guild,purchase_id))

    async def test_cash_handover_partial_exchange_and_replay(self):
        land, receipt = await self.purchase(blocks=3)
        await self.deposit(90,request_id=3,treasury=True)
        results = await asyncio.gather(self.handover(receipt,2),self.handover(receipt,2))
        self.assertEqual(sum(r["duplicate"] for r in results),1)
        r = results[0]
        self.assertEqual((r["physical"],r["total"],r["treasury_debit"],r["land_debit"],r["remaining"]),(14,74,60,0,1))
        entry = (await db.get_ledger_history(land["id"]))[0]
        self.assertEqual((entry["id"],entry["recorded_by"],entry["type"],entry["blocks"]),(r["delivery_entry_id"],900,"delivered",2))
        self.assertIn(f"purchase #{receipt['operation_id']}",entry["note"])
        self.assertIn("14 ems received",entry["note"])
        row, = await db.get_all_ledger_status(self.guild)
        self.assertEqual((row["outstanding"],row["payments"]["due_ems"],row["payments"]["physical_ems"]),(1,7,14))
        with self.assertRaisesRegex(ValueError,"different"):
            await banners.create(self.guild,900,receipt["operation_id"],2,"Cash received",admin=True,
                                 request_id=10,land_payment="physical")
        final = await asyncio.gather(self.handover(receipt,request_id=11),self.handover(receipt,request_id=12),
                                     return_exceptions=True)
        self.assertEqual(sum(isinstance(x,ValueError) for x in final),1)
        self.assertEqual((await db.get_ledger_balance(land["id"]))["outstanding"],0)
        self.assertEqual(await self.balance(treasury=True),0)
        self.assertEqual((await public.statement(self.guild))["unsold"],4)

    async def test_previously_delivered_purchase_cannot_use_another_open_delivery(self):
        land, first = await self.purchase(chunks=26)
        await self.remove_delivery_link_from_receipt(first["operation_id"])
        await db.add_ledger_delivered(land["id"],self.guild,1)
        await db.update_reserve_blocks(self.guild,4)
        second = await bank.buy_claim(self.guild,10,request_id=3,kind="reserve")
        with self.assertRaisesRegex(ValueError,"Only 0 banners can be matched"):
            await self.handover(first)
        result = await self.handover(second)
        self.assertEqual((result["physical"],await self.balance(treasury=True)),(56,19))
        self.assertEqual((await db.get_ledger_balance(land["id"]))["outstanding"],0)
        self.assertEqual((await public.statement(self.guild))["payments"]["due_ems"],37)

    async def test_legacy_open_purchase_and_out_of_order_linked_deliveries(self):
        land, first = await self.purchase(chunks=26)
        await self.remove_delivery_link_from_receipt(first["operation_id"])
        await db.update_reserve_blocks(self.guild,4)
        second = await bank.buy_claim(self.guild,10,request_id=3,kind="reserve")
        await self.handover(second)
        await self.handover(first,request_id=11)
        self.assertEqual((await db.get_ledger_balance(land["id"]))["outstanding"],0)

    async def test_handover_requires_cash_and_an_open_delivery(self):
        land, paid = await self.purchase(payment="bank",funds=7)
        with self.assertRaisesRegex(ValueError,"manual purchase"):
            await self.handover(paid)
        free = await self.land(owner=20,chunks=0,name="New Keep")
        await self.approval(free)
        free_purchase = await bank.buy_claim(self.guild,20,request_id=4)
        with self.assertRaisesRegex(ValueError,"manual purchase"):
            await self.handover(free_purchase)
        await db.add_ledger_delivered(land["id"],self.guild,2)
        await db.update_reserve_blocks(self.guild,4)
        reserve = await bank.buy_claim(self.guild,10,request_id=5,kind="reserve")
        await db.add_ledger_owed(land["id"],self.guild,1)
        with self.assertRaisesRegex(ValueError,"Only 0 banners can be matched"):
            await self.handover(reserve)
        await db.delete_land(land["id"])
        with self.assertRaisesRegex(ValueError,"archived"):
            await self.handover(reserve)

    async def test_handover_failure_rolls_back_delivery_cash_and_subsidy(self):
        land, receipt = await self.purchase()
        with self.assertRaisesRegex(ValueError,"Central treasury needs 30"):
            await self.handover(receipt)
        await self.deposit(30,request_id=3,treasury=True)
        with patch.object(bank,"_record",side_effect=RuntimeError("audit unavailable")),self.assertRaises(RuntimeError):
            await self.handover(receipt)
        self.assertEqual((await db.get_ledger_balance(land["id"]))["outstanding"],1)
        self.assertEqual((await public.statement(self.guild))["payments"]["due_ems"],7)
        self.assertEqual(await self.balance(treasury=True),30)
        self.assertFalse((await self.handover(receipt))["duplicate"])

    async def test_older_rotation_receipt_and_standalone_partial_settlement(self):
        land = await self.land()
        offer = await db.create_rotation_offer(self.guild,land["id"])
        await public.accept_rotation(self.guild,offer,land["id"],2,7,37,900)
        batch, = (await banners.status(self.guild,900,admin=True))["batches"]
        receipt = {"operation_id":batch["id"],"land_id":land["id"]}
        await self.remove_delivery_link_from_receipt(batch["id"])
        await self.deposit(60,request_id=3,treasury=True)
        await self.create(receipt,land_payment="physical")
        with self.assertRaisesRegex(ValueError,"different"):
            await self.handover(receipt)
        with self.assertRaisesRegex(ValueError,"No tracked"):
            await banners.create(self.guild+1,900,batch["id"],1,"Cash received",admin=True,request_id=11,
                                 land_payment="physical",delivery_land_id=land["id"])
        await self.handover(receipt,request_id=11)
        self.assertEqual((await db.get_ledger_balance(land["id"]))["outstanding"],1)
        self.assertEqual((await public.statement(self.guild))["payments"]["due_ems"],0)

    async def test_payment_liability_survives_delivery_and_partial_settlement(self):
        land, receipt = await self.purchase(blocks=3)
        await db.add_ledger_delivered(land["id"],self.guild,3,note="Paid in full")
        await self.deposit(90,request_id=3,treasury=True)
        await self.deposit(7,request_id=4,land_name="Test Keep")
        await self.create(receipt,land_payment="physical")
        await self.create(receipt,request_id=11)
        await self.create(receipt,request_id=11)
        row, = await db.get_all_ledger_status(self.guild)
        self.assertEqual(row["outstanding"],0)
        p = row["payments"]
        self.assertEqual((p["due_blocks"],p["due_ems"],p["bank_blocks"],p["bank_ems"],
                          p["physical_blocks"],p["physical_ems"]),(1,7,1,7,1,7))
        self.assertEqual((await public.statement(self.guild))["payments"]["due_ems"],7)
        await db.add_ledger_owed(land["id"],self.guild,2,note="manual payment")
        self.assertIn("Payment unverified · 2",land_status((await db.get_all_ledger_status(self.guild))[0]))
        await db.delete_land(land["id"])
        archived, = await db.get_all_ledger_status(self.guild)
        self.assertIsNone(archived["owner_id"])
        self.assertEqual(archived["payments"]["due_ems"],7)

    async def test_bank_paid_free_and_reserve_premium_counts(self):
        _,receipt = await self.purchase(payment="bank",funds=7)
        await db.update_reserve_blocks(self.guild,4)
        reserve = await bank.buy_claim(self.guild,10,request_id=3,kind="reserve")
        free = await self.land(owner=20,chunks=0,name="New Keep")
        await self.approval(free)
        await bank.buy_claim(self.guild,20,request_id=4,payment="bank")
        before = (await public.statement(self.guild))["payments"]
        self.assertEqual((before["due_ems"],before["bank_ems"],before["bank_blocks"],before["free_blocks"]),(56,7,1,1))
        await self.create(reserve,land_payment="physical")
        after = (await public.statement(self.guild))["payments"]
        self.assertEqual((after["due_ems"],after["physical_ems"],after["bank_ems"]),(0,56,7))
        self.assertEqual((await public.statement(self.guild+1))["payments"]["tracked"],0)

    async def test_bank_receipt_predating_tracker_is_evidence_of_payment(self):
        land = await self.land()
        legacy = dict(kind="normal",land_id=land["id"],land_name=land["name"],payment="bank",unit_price=7,total=14,blocks=2)
        async with bank.write(self.guild) as conn:
            await bank._record(conn,self.guild,10,76,"claim-normal","historic bank receipt",legacy,[])
        await db.add_ledger_owed(land["id"],self.guild,3)
        row, = await db.get_all_ledger_status(self.guild,land["id"])
        self.assertEqual((row["payments"]["bank_blocks"],row["payments"]["bank_ems"]),(2,14))
        self.assertIn("Payment unverified · 1",land_status(row))
        self.assertEqual((await banners.status(self.guild,900,admin=True))["batches"],[])

    async def test_public_price_results_stock_and_cash(self):
        opening = await public.statement(self.guild)
        self.assertEqual((opening["produced"], opening["unsold"], opening["liability"]), (7, 7, 259))
        land, reduced = await self.purchase(blocks=2, payment="bank", funds=14)
        await bank.buy_claim(self.guild,10,request_id=2,payment="bank")
        large = await self.land(owner=20, chunks=26, name="Large Keep")
        await self.approval(large)
        full = await bank.buy_claim(self.guild,20,request_id=3)
        await db.update_reserve_blocks(self.guild,4)
        reserve = await bank.buy_claim(self.guild,10,request_id=4,kind="reserve")
        self.assertEqual([r["sale_result"] for r in (full,reduced,reserve)], [0,-60,19])
        self.assertEqual(reduced["released_blocks"]*reduced["banner"]["unit_cost"],74)
        r = await public.statement(self.guild)
        self.assertEqual((r["unsold"],r["liability"],r["treasury"]),(3,111,14))
        self.assertEqual(r["position"],-152)
        self.assertEqual(r["sales"]["reduced"]["transferred"],14)
        self.assertEqual(r["sales"]["reserve"]["transferred"],0)
        receipt = await self.create(reserve,land_payment="physical")
        self.assertEqual((receipt["physical"], receipt["treasury_debit"]), (56,-19))
        self.assertTrue((await self.create(reserve,land_payment="physical"))["duplicate"])
        after = await public.statement(self.guild)
        self.assertEqual((after["liability"],after["treasury"],after["sales"]),(111,33,r["sales"]))
        self.assertEqual((await public.statement(self.guild+1))["liability"],259)

    async def test_reserve_bank_sale_and_unfunded_attempt(self):
        await self.land(chunks=0)
        await db.update_reserve_blocks(self.guild,4)
        with self.assertRaisesRegex(ValueError,"Insufficient"):
            await bank.buy_claim(self.guild,10,request_id=2,kind="reserve",payment="bank")
        self.assertEqual((await public.statement(self.guild))["unsold"],7)
        await self.deposit(56,land_name="Test Keep")
        r = await bank.buy_claim(self.guild,10,request_id=2,kind="reserve",payment="bank")
        await self.create(r)
        self.assertEqual(await self.balance(treasury=True),19)
        self.assertEqual((await public.statement(self.guild))["sales"]["reserve"]["transferred"],56)

    async def test_manual_reserve_collects_full_price_from_land_at_settlement(self):
        await self.land(chunks=0)
        await db.update_reserve_blocks(self.guild,4)
        await self.deposit(37,land_name="Test Keep")
        r = await bank.buy_claim(self.guild,10,request_id=2,kind="reserve")
        self.assertEqual((await self.totals())["premium_due"],19)
        with self.assertRaisesRegex(ValueError,"Land needs 56"):
            await self.create(r)
        await self.deposit(19,request_id=3,land_name="Test Keep")
        settled = await self.create(r)
        self.assertEqual((settled["land_debit"],settled["treasury_debit"]),(56,-19))
        self.assertEqual((await self.balance(treasury=True),await self.balance(land_name="Test Keep")),(19,0))
        self.assertEqual((await self.totals())["premium_due"],0)

    async def test_production_carry_and_sales_beyond_the_weekly_allowance(self):
        await self.purchase(blocks=9,chunks=26)
        await public.set_weekly_production(self.guild,3)
        opening = await public.statement(self.guild)
        self.assertEqual((opening["unsold"], opening["sales"]["full"]["released"]), (0,7))
        with patch.object(bank,"now",return_value=AT+timedelta(weeks=2)):
            await asyncio.gather(public.weekly_production(self.guild), public.weekly_production(self.guild))
            week = await public.statement(self.guild)
            lifetime = await public.statement(self.guild,all_time=True)
            self.assertEqual((week["produced"],week["sales"],week["unsold"]),(3,{},6))
            self.assertEqual((lifetime["produced"],lifetime["sales"]["full"]["sold"]),(13,9))
            await banners.cost(self.guild,admin=True,amount=50)
            r = await public.statement(self.guild,all_time=True)
            self.assertEqual((r["liability"],r["sales"]["full"]["cost"]),(300,333))

    async def test_opening_week_imports_actual_old_prices_without_recharging(self):
        land = await self.land()
        previous = dict(kind="normal", payment="manual", total=100, blocks=2, banner=dict(unit_cost=37))
        async with db.DBConnection() as conn:
            await conn.execute(f"INSERT INTO {bank.table('operations')} (guild_id,request_id,actor_id,action,reason,created_at,receipt) "
                               "VALUES (?,?,?,'claim-normal','legacy',?,?)", (self.guild,1,10,AT.isoformat(),json.dumps(previous)))
            for at in (AT,AT-timedelta(weeks=1)):
                await conn.execute("INSERT INTO purchases (land_id,type,price_paid,purchased_at) VALUES (?,'rotation',7,?)",
                                   (land["id"],at.isoformat()))
        await db.record_purchase(land["id"],"strategic",0)
        report = await public.statement(self.guild)
        self.assertEqual((report["unsold"], report["treasury"]), (3,0))
        self.assertEqual(report["sales"]["other"]["revenue"],100)
        self.assertEqual((report["sales"]["reduced"]["sold"],report["sales"]["reduced"]["revenue"]), (2,7))
        self.assertEqual((await self.totals())["pending"],0)

    async def test_rotation_auction_and_strategic_grants_book_each_allocation_once(self):
        land = await self.land()
        land_id = land["id"]
        offer = await db.create_rotation_offer(self.guild,land_id)
        with patch.object(public,"record_sale",side_effect=RuntimeError("failed journal")), self.assertRaises(RuntimeError):
            await public.accept_rotation(self.guild,offer,land_id,2,7,37,900)
        self.assertEqual((await self.state(land))["chunks"],3)
        self.assertEqual(await public.accept_rotation(self.guild,offer,land_id,2,7,37,900),5)
        with self.assertRaises(ValueError):
            await public.accept_rotation(self.guild,offer,land_id,2,7,37,900)
        await db.update_reserve_blocks(self.guild,5)
        await public.strategic_grant(self.guild,land_id,900,77)
        with self.assertRaises(ValueError):
            await public.strategic_grant(self.guild,land_id,900,77)
        auction = await db.create_auction(self.guild,2,AT.isoformat(),AT.isoformat())
        await db.place_auction_bid(auction,land_id,60)
        await public.settle_auction(self.guild,auction,900)
        self.assertIsNone(await public.settle_auction(self.guild,auction,900))
        r = await public.statement(self.guild)
        self.assertEqual((r["unsold"],r["sales"]["reserve"]["revenue"],r["sales"]["reduced"]["sold"]),(3,60,3))
        self.assertEqual((await db.get_reserve(self.guild))["total_blocks"],3)
        self.assertEqual(await self.state(land),dict(chunks=7,purchases=4,deliveries=2))
        status = await banners.status(self.guild,900,admin=True)
        self.assertEqual((status["payments"]["due_blocks"],status["payments"]["due_ems"]),(3,74))
        auction_purchase = next(row for row in status["batches"] if row["sale_unit"]==60)
        await self.create({"operation_id":auction_purchase["id"]},land_payment="physical")
        self.assertEqual((await public.statement(self.guild))["payments"]["due_ems"],14)
        self.assertEqual(await self.balance(treasury=True),23)

    async def test_fixed_split_and_insufficient_land_never_increases_subsidy(self):
        land,r = await self.purchase()
        await self.deposit(100,request_id=3,treasury=True)
        self.assertEqual(await self.totals(),dict(pending=1,total=37,land_share=7,central_share=30,prepaid=0,destroyed=0,premium_due=0))
        with self.assertRaisesRegex(ValueError,"Land needs 7"):
            await self.create(r)
        self.assertEqual(await self.balance(treasury=True),100)
        self.assertEqual((await self.totals())["pending"],1)
        await self.deposit(7,request_id=4,land_name="Test Keep")
        made = await self.create(r)
        self.assertEqual((made["land_debit"],made["treasury_debit"],made["total"]),(7,30,37))
        self.assertEqual(await self.balance(land_name="Test Keep"),0)
        self.assertEqual(await self.balance(treasury=True),70)
        self.assertEqual((await self.totals())["destroyed"],37)
        self.assertEqual((await self.state(land))["deliveries"],1)
        self.assertEqual((await db.get_ledger_balance(land["id"]))["outstanding"],1)

    async def test_prepaid_bank_contribution_is_only_debited_once(self):
        _,r = await self.purchase(payment="bank",funds=7)
        self.assertEqual((await self.totals())["prepaid"],7)
        with self.assertRaisesRegex(ValueError,"Central treasury needs 37"):
            await self.create(r)
        await self.deposit(30,request_id=3,treasury=True)
        with self.assertRaisesRegex(ValueError,"already paid"):
            await self.create(r,land_payment="physical")
        made=await self.create(r)
        self.assertEqual((made["land_debit"],made["treasury_debit"]),(0,37))
        self.assertEqual(await self.balance(land_name="Test Keep"),0)
        self.assertEqual(await self.balance(treasury=True),0)
        self.assertTrue((await self.create(r))["duplicate"])
        with self.assertRaisesRegex(ValueError,"Only 0"):
            await self.create(r,request_id=11)
        async with db.DBConnection() as conn:
            burn=await conn.fetchone(f"SELECT SUM(delta) AS delta FROM {bank.table('entries')} WHERE operation_id=?",(made["operation_id"],))
        self.assertEqual(burn["delta"],-37)

    async def test_physical_land_payment_only_burns_fixed_subsidy_from_bank(self):
        _,r=await self.purchase(blocks=2)
        await self.deposit(60,request_id=3,treasury=True)
        made=await self.create(r,blocks=2,land_payment="physical")
        self.assertEqual((made["land_debit"],made["physical"],made["treasury_debit"],made["total"]),(0,14,60,74))
        self.assertEqual(await self.balance(land_name="Test Keep"),0)
        self.assertEqual(await self.balance(treasury=True),0)
        row=await banners.show(self.guild,10,r["operation_id"],admin=False)
        self.assertEqual(row["history"][0]["physical_land_payment"],14)
        with self.assertRaisesRegex(ValueError,"different"):
            await self.create(r,blocks=2,land_payment="bank")

    async def test_partial_creation_concurrency_replay_and_account_liabilities(self):
        _,r=await self.purchase(blocks=3)
        await self.deposit(21,request_id=3,land_name="Test Keep")
        await self.deposit(90,request_id=4,treasury=True)
        results=await asyncio.gather(self.create(r,blocks=2),self.create(r,blocks=2))
        self.assertEqual(sum(x["duplicate"] for x in results),1)
        self.assertEqual((await self.totals())["pending"],1)
        account=await bank.account(self.guild,10,admin=False,land_name="Test Keep")
        self.assertEqual((account["balance"],account["banners"]["land_share"]),(7,7))
        results=await asyncio.gather(self.create(r,request_id=11),self.create(r,request_id=12),return_exceptions=True)
        self.assertEqual(sum(isinstance(x,ValueError) for x in results),1)
        self.assertEqual((await self.totals())["destroyed"],111)
        self.assertEqual(await self.balance(treasury=True),0)

    async def test_free_land_subsidy_and_full_price_sale_at_cost(self):
        _,r=await self.purchase(chunks=0)
        self.assertEqual((r["banner"]["land_unit"],(await self.totals())["central_share"]),(0,37))
        await self.deposit(37,request_id=3,treasury=True)
        self.assertEqual((await self.create(r))["land_debit"],0)
        land=await self.land(owner=20,chunks=26,name="Large Keep")
        await self.approval(land)
        await self.deposit(50,request_id=4,land_name="Large Keep")
        r=await bank.buy_claim(self.guild,20,request_id=5,payment="bank")
        made=await self.create(r,request_id=11)
        self.assertEqual((made["central_share"],made["land_share"]),(0,37))
        self.assertEqual(await self.balance(treasury=True),0)
        self.assertEqual(await self.balance(land_name="Large Keep"),13)

    async def test_cost_snapshots_permissions_guild_isolation_and_archived_land(self):
        land,r=await self.purchase()
        for func in (banners.cost(self.guild,admin=False,amount=99),
                     banners.status(self.guild,10,admin=False),
                     banners.status(self.guild,11,admin=False,land_name="Test Keep"),
                     banners.show(self.guild,11,r["operation_id"],admin=False),
                     banners.create(self.guild,10,r["operation_id"],1,"No",admin=False,request_id=11),
                     banners.show(self.guild+1,900,r["operation_id"],admin=True)):
            with self.assertRaises(ValueError):
                await func
        await db.add_officer(land["id"],11)
        self.assertEqual((await banners.show(self.guild,11,r["operation_id"],admin=False))["unit_cost"],37)
        await banners.cost(self.guild,admin=True,amount=40)
        second=await self.land(owner=20,name="Second")
        await self.approval(second)
        r2=await bank.buy_claim(self.guild,20,request_id=3)
        self.assertEqual(r2["banner"]["unit_cost"],40)
        await db.delete_land(land["id"])
        with self.assertRaises(ValueError):
            await banners.show(self.guild,10,r["operation_id"],admin=False)
        self.assertEqual((await banners.show(self.guild,900,r["operation_id"],admin=True))["unit_cost"],37)
        await self.deposit(30,request_id=4,treasury=True)
        self.assertEqual((await self.create(r,land_payment="physical"))["total"],37)

    async def test_creation_and_checkout_failures_roll_back_all_effects(self):
        land,r=await self.purchase(funds=7)
        await self.deposit(30,request_id=3,treasury=True)
        original=db.DBConnection.execute
        async def fail(conn,query,params=()):
            if f"INSERT INTO {banners.table('creations')}" in query:
                raise RuntimeError("Creation audit write failure")
            await original(conn,query,params)
        with patch.object(db.DBConnection,"execute",fail),self.assertRaises(RuntimeError):
            await self.create(r)
        self.assertEqual(await self.balance(land_name="Test Keep"),7)
        self.assertEqual(await self.balance(treasury=True),30)
        self.assertEqual((await self.totals())["pending"],1)
        self.assertFalse((await self.create(r))["duplicate"])
        other=await self.land(owner=20,name="Other")
        await self.approval(other)
        with patch.object(banners,"record_batch",side_effect=RuntimeError("Batch write failure")),self.assertRaises(RuntimeError):
            await bank.buy_claim(self.guild,20,request_id=20)
        self.assertEqual(await self.state(other),dict(chunks=3,purchases=0,deliveries=0))
        self.assertIsNotNone(await db.get_approved_request(other["id"]))


class BannerSQLite(BannerContract,unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.enterContext(patch.object(db,"IS_POSTGRES",False))
        self.enterContext(patch.object(db,"DB_PATH",str(Path(temp.name)/"test.db")))
        self.enterContext(patch.object(bank,"now",return_value=AT))
        self.guild=100
        await db.init_db()

    async def test_commands_private_and_creation_requires_administrator(self):
        _,r=await self.purchase()
        cog=BannerCog()
        i=interaction(self.guild)
        await cog.interaction_check(i)
        i.response.defer.assert_awaited_once_with(ephemeral=True)
        await cog.status.callback(cog,i,land_name="Test Keep")
        self.assertTrue(i.followup.send.await_args.kwargs["ephemeral"])
        await cog.create.callback(cog,i,r["operation_id"],1,"Unapproved")
        self.assertIn("Only Discord administrators",i.followup.send.await_args.kwargs["content"])
        self.assertEqual((await self.totals())["pending"],1)

    async def test_deliver_optional_cash_receipt_and_notes(self):
        land,r=await self.purchase(blocks=2)
        cog = LedgerCog(None)
        owner = interaction(self.guild)
        owner.user.display_name = "Owner"
        await cog.ledger_deliver.callback(cog,owner,"Test Keep",cash_receipt=r["operation_id"])
        self.assertIn("Only Discord administrators",owner.followup.send.await_args.kwargs["content"])
        self.assertEqual((await db.get_ledger_balance(land["id"]))["outstanding"],2)
        with patch("cogs.ledger._is_staff",return_value=False):
            await cog.ledger_deliver.callback(cog,owner,"Test Keep",note="Paid on Tuesday")
        self.assertFalse(owner.response.defer.await_args.kwargs["ephemeral"])
        self.assertEqual((await public.statement(self.guild))["payments"]["due_ems"],14)
        await self.deposit(30,request_id=3,treasury=True)
        admin = interaction(self.guild,admin=True)
        admin.namespace = SimpleNamespace(land_name="Test Keep")
        self.assertEqual([c.value for c in await cash_receipt_choices(admin,"")],[r["operation_id"]])
        self.assertEqual(await cash_receipt_choices(owner,""),[])
        await cog.ledger_deliver.callback(cog,admin,"Test Keep",note="At east gate",cash_receipt=r["operation_id"])
        admin.response.defer.assert_awaited_once_with(ephemeral=True)
        reply = admin.followup.send.await_args.kwargs
        self.assertTrue(reply["ephemeral"])
        self.assertIn("**7 ems**",reply["content"])
        self.assertIn("At east gate",(await db.get_ledger_history(land["id"]))[0]["note"])
        self.assertEqual((await db.get_ledger_balance(land["id"]))["outstanding"],0)
        self.assertEqual((await public.statement(self.guild))["payments"]["due_ems"],7)

    async def test_public_command_publishes_only_aggregate_figures(self):
        await self.purchase(payment="bank", funds=20)
        cog, i = BankCog(), interaction(self.guild)
        i.command = cog.public_account
        await cog.interaction_check(i)
        await cog.public_account.callback(cog,i)
        i.response.defer.assert_awaited_once_with(ephemeral=False)
        reply = i.followup.send.await_args.kwargs
        self.assertFalse(reply["ephemeral"])
        contents = str(reply["embed"].to_dict())
        self.assertIn("222 ems liability", contents)
        self.assertNotIn("Test Keep", contents)
        self.assertNotIn("Counted deposit", contents)

    async def test_private_ledger_status_and_balance_explain_pending_payment(self):
        await self.purchase(blocks=2)
        cog, i = LedgerCog(None), interaction(self.guild)
        with patch("cogs.ledger._is_staff",return_value=False):
            await cog.ledger_status.callback(cog,i)
        self.assertIn("Staff only",i.followup.send.await_args.args[0])
        with patch("cogs.ledger._is_staff",return_value=True):
            for command in (cog.ledger_status,cog.ledger_balance):
                await command.callback(cog,i)
                args = i.followup.send.await_args.kwargs
                self.assertTrue(args["ephemeral"])
                self.assertIn("14 ems",str(args["embed"].to_dict()))

    async def test_buttons_open_forms_and_refresh_after_delivery_and_cash(self):
        land,r = await self.purchase(chunks=26,blocks=2)
        i = interaction(self.guild,user=900,admin=True)
        i.edit_original_response = AsyncMock()
        with patch("cogs.ledger._is_staff",new=AsyncMock(return_value=True)):
            _, view = await ledger_report(i,1,land["id"])
            self.assertIn(view.pickup,view.children)
            await view.pickup.callback(i)
            form = i.response.send_modal.await_args.args[0]
            self.assertIn(str(r["operation_id"]),form.title)
            self.assertEqual(form.limit,2)
            self.assertIn("37",form.quantity.label)
            form.quantity._value = "1"
            await form.on_submit(i)
            self.assertIn("37 ems received",i.edit_original_response.await_args.kwargs["content"])
            self.assertTrue(view.is_finished())
            view = i.edit_original_response.await_args.kwargs["view"]
            self.assertEqual(view.pickup_limit,1)
            await view.deliver.callback(i)
            form = i.response.send_modal.await_args.args[0]
            form.quantity._value = "1"
            await form.on_submit(i)
            view = i.edit_original_response.await_args.kwargs["view"]
            self.assertNotIn(view.pickup,view.children)
            self.assertNotIn(view.deliver,view.children)
            self.assertIn(view.collect,view.children)
            await view.collect.callback(i)
            form = i.response.send_modal.await_args.args[0]
            form.quantity._value = "1"
            i.id += 1
            await form.on_submit(i)
            self.assertIn("payment only",i.edit_original_response.await_args.kwargs["content"])
            view = i.edit_original_response.await_args.kwargs["view"]
            self.assertEqual({button.label for button in set(view.children)-{view.refresh,view.back}},
                             {"Settlement","Delivery history","Banner purchases","Add owed entry"})
            self.assertTrue({view.refresh,view.back}.issubset(view.children))
        current, = await db.get_all_ledger_status(self.guild,land["id"])
        self.assertEqual((current["total_delivered"],current["payments"]["physical_ems"]),(2,74))

    async def test_ledger_forms_recheck_reader_role_and_quantity(self):
        land,_ = await self.purchase(chunks=26)
        admin = interaction(self.guild,user=900,admin=True)
        staff = interaction(self.guild,user=901)
        with patch("cogs.ledger._is_staff",new=AsyncMock(return_value=True)) as staff_check:
            _, staff_view = await ledger_report(staff,1,land["id"])
            self.assertIn(staff_view.deliver,staff_view.children)
            self.assertNotIn(staff_view.collect,staff_view.children)
            self.assertNotIn(staff_view.pickup,staff_view.children)
            _, admin_view = await ledger_report(admin,1,land["id"])
            await admin_view.pickup.callback(staff)
            staff.response.send_modal.assert_not_awaited()
            await admin_view.pickup.callback(admin)
            form = admin.response.send_modal.await_args.args[0]
            form.quantity._value = "2"
            await form.on_submit(admin)
            self.assertIn("whole quantity",admin.response.send_message.await_args.args[0])
            form.quantity._value = "1"
            admin.permissions.administrator = False
            await form.on_submit(admin)
            self.assertIn("permission",admin.followup.send.await_args.args[0])
            await staff_view.deliver.callback(staff)
            form = staff.response.send_modal.await_args.args[0]
            form.quantity._value = "1"
            staff_check.return_value = False
            await form.on_submit(staff)
            self.assertIn("permission",staff.followup.send.await_args.args[0])
        self.assertEqual((await db.get_ledger_balance(land["id"]))["outstanding"],1)

    async def test_receipt_picker_pages_keep_the_land_and_expire_old_forms(self):
        land, first = await self.purchase(chunks=26)
        await db.update_reserve_blocks(self.guild,13)
        for request_id in range(20,30):
            await bank.buy_claim(self.guild,10,kind="reserve",request_id=request_id)
        i = interaction(self.guild,user=900,admin=True)
        i.edit_original_response = AsyncMock()
        with patch("cogs.ledger._is_staff",return_value=True):
            _, view = await ledger_report(i,2,land["id"])
            pick = next(c for c in view.children if hasattr(c,"options"))
            self.assertEqual(len(pick.options),10)
            pick._values = [pick.options[1].value]
            await pick.callback(i)
            view = i.edit_original_response.await_args.kwargs["view"]
            self.assertEqual(view.purchase["id"],int(pick.options[1].value))
            await view.pickup.callback(i)
            old_form = i.response.send_modal.await_args.args[0]
            await view.older.callback(i)
            older = i.edit_original_response.await_args.kwargs["view"]
            self.assertEqual((older.page,older.selection.land_id,older.purchase["id"]),(2,land["id"],first["operation_id"]))
            self.assertTrue(older.older.disabled)
            await old_form.on_submit(i)
            self.assertIn("latest controls",i.response.send_message.await_args.args[0])
            self.assertEqual((await db.get_ledger_balance(land["id"]))["outstanding"],11)

    async def test_ledger_directory_navigation_uses_live_staff_access(self):
        for n in range(6):
            await self.land(owner=10+n, name=f"Keep {n}")
        cog, i = LedgerCog(None), interaction(self.guild)
        i.edit_original_response = AsyncMock()
        with patch("cogs.ledger._is_staff", return_value=True):
            await cog.ledger_status.callback(cog,i)
            first = i.followup.send.await_args.kwargs["view"]
            await first.next_page.callback(i)
            second = i.edit_original_response.await_args.kwargs["view"]
            self.assertTrue(first.is_finished())
            self.assertTrue(second.next_page.disabled)
            pick = next(c for c in second.children if hasattr(c,"options"))
            pick._values = ["0"]
            await pick.callback(i)
            details = i.edit_original_response.await_args.kwargs
            self.assertIn("Keep 5",details["embed"].title)
            await details["view"].back.callback(i)
            current = i.edit_original_response.await_args.kwargs["view"]
            self.assertEqual(current.page,2)
        with patch("cogs.ledger._is_staff", return_value=False):
            await current.refresh.callback(i)
        self.assertIsNone(i.edit_original_response.await_args.kwargs["embed"])

    async def test_history_preserves_long_notes_and_land_choice_permissions(self):
        land = await self.land(name="100% Keep")
        await self.land(name="Elsewhere",owner=25)
        await db.add_officer(land["id"],11)
        i = interaction(self.guild,user=11)
        i.edit_original_response = AsyncMock()
        note = "🌅"*4800 + "end of note"
        await db.add_ledger_owed(land["id"],self.guild,1,note=note)
        cog = LedgerCog(None)
        with patch("cogs.ledger._is_staff", return_value=False):
            self.assertEqual([c.name for c in await settlement_choices(i,"%")],["100% Keep"])
            self.assertEqual(len(await settlement_choices(i,"")),1)
            await cog.ledger_history.callback(cog,i,land_name="100% Keep")
            call = i.followup.send.await_args.kwargs
            self.assertTrue(call["ephemeral"])
            descriptions = []
            while True:
                descriptions.append(call["embed"].description)
                self.assertLessEqual(len(descriptions[-1].encode("utf-16-le"))//2,4096)
                if call["view"].next_page.disabled:
                    break
                await call["view"].next_page.callback(i)
                call = i.edit_original_response.await_args.kwargs
            self.assertIn(note,"".join(descriptions))


@unittest.skipUnless(os.environ.get("TEST_DATABASE_URL"),"needs disposable PostgreSQL")
class BannerPostgres(BannerContract,unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(db,"IS_POSTGRES",True))
        self.enterContext(patch.object(db,"DATABASE_URL",os.environ["TEST_DATABASE_URL"]))
        self.enterContext(patch.object(db,"_pool",None))
        self.enterContext(patch.object(db,"_pool_lock",asyncio.Lock()))
        self.enterContext(patch.object(bank,"now",return_value=AT))
        self.guild=uuid4().int>>66
        await db.init_db()
        self.addAsyncCleanup(db._pool.close)

    async def test_schema_is_private_and_rls_enabled(self):
        async with db.DBConnection() as conn:
            row=await conn.fetchone("SELECT bool_and(relrowsecurity) AS rls,count(*) AS tables,"
                "has_schema_privilege('public','sunset_banners','USAGE') AS public_access "
                "FROM pg_class WHERE relnamespace='sunset_banners'::regnamespace AND relkind='r'")
        self.assertEqual(row,dict(rls=True,tables=4,public_access=False))
