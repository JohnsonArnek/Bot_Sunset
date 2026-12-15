# Sunset bot

## Administrator panel

Discord administrators can run `/admin panel` in a server. The private panel
expires after ten minutes of inactivity. The home screen counts pending claims, deeds
awaiting review, undelivered banners and outstanding manual payments.
**Refresh** updates the counts. Each shortcut opens a separate private screen
so you can return to the same panel.

| Start here | What you can do |
| --- | --- |
| Needs attention, Claim queue, Claim banners, Delivery ledger | Review claims, manage reserve and leftover stock, record deliveries and confirm cash payments |
| Settlements, Bank accounts, Banner costs | Open a land, manage accounts, inspect purchase receipts and follow them to the settlement ledger |
| Open quests, Officials, Military depots | Manage quests, appoint or dismiss Hands and Tribunes, manage stock and plan transport |
| More screens | Open member management, treasury, distribution, deed reviews, honours, transport, server settings or handbooks |

**Browse commands by group** lists the registered slash commands, their required
inputs and shortcuts to related screens. The directory includes commands that
still need to be typed, such as `/config set`, auction and
rotation changes, and server resets. Opening a group runs none of its commands.
Individual screens retain their normal permissions and confirmations.

## Settlement administration

Open **Start here → Needs my attention**. Staff see shortcuts to **Settlements**,
**Claim queue**, **Claim banners** and **Delivery ledger** even when their list is empty. Selecting
an item opens a separate private screen. Refresh the list after completing work.

| Screen | Available actions |
| --- | --- |
| Settlements | Staff can register a settlement by choosing its owner, name and starting chunks. |
| Settlement settings | Staff can set territory and additional residents or enter a change such as `+3` or `-2`. Additional residents count toward population without changing Discord membership. |
| Transfer ownership | Staff or the owner can review and confirm a new owner. The bank, delivery history and purchases stay with the settlement. |
| View delivery | Owners and officers can browse delivery history. Staff can record deliveries and add owed entries with a correction reason. |
| Banner purchases | Administrators can open a settlement's receipts from its private profile or ledger. Review the quantity, payment method and exact bank changes before confirming creation. |

Recording creation alone leaves delivery outstanding. To hand over banners and
receive payment together, use **Deliver and collect cash** in the ledger.
**Confirm cash only** settles the selected purchase without recording delivery.

Staff see a single summary for pending claims. Normal weekly allocation remains
automatic. Offers appear for their owner and also for staff in the final 48 hours.
Staff can inspect auctions in their final 24 hours, after the deadline, or when
automation is disabled or the closing time is invalid. Administrators also see
uncreated purchases, including bank-paid receipts. Alerts appear on demand and
do not send any additional messages.

## Claim banner inventory

Open **Claim banners** from `/admin panel` or **Needs my attention**. Anyone
can check current stock with `/reserve view`. **Open privately** gives staff the
management screen. **Buy banners** takes settlement owners to checkout.
The private report and checkout both have **Refresh**. Checkout shows how many
banners are available in each pool and what the settlement would pay for one.

The total is reserve plus leftovers. Reserve banners above the protected
minimum sell at the reserve price. Leftovers sell at the settlement's normal
price. A live auction shares the reserve pool and deducts its winners at
settlement. Pending requests, open weekly offers and undelivered purchases
are shown separately. The public account estimates unsold production independently.

- Use **Edit reserve**, **Edit leftovers** or **Protected minimum**. Enter
  `10` to set the count, `+3` to add three, or `-2` to subtract two.
- Move banners between pools to reclassify them without changing the total.
  Protected banners cannot move into the leftover pool.
- **Free grant** lets staff choose a settlement and confirm one free reserve
  allocation. The existing strategic grant rules apply.
- Every change shows a preview. If someone buys a banner or changes stock
  before confirmation, the screen reloads current counts for another review.
  A correction or move has no effect on sales, payments or deliveries.

## Discord handbooks

Use `/sunset help` for a private library matched to your server responsibilities,
or `/sunset help topic:...` to search and open an article directly. Handbooks cover
citizens, settlement leadership, Tribunes, Hands, civil administration, war and
logistics, and bot administration. Menus and search suggestions only show articles
you can read. Reading a guide does not grant permission to run its commands.

Articles are stored privately per server, outside this public repository.
See [Handbook setup and publishing](docs/HANDBOOKS.md) for access rules and the
operator import tool. The schema is created on startup; new servers need an
article import. No additional hosting service or environment variable is needed.

## Central bank

Each server has personal accounts, settlement accounts and a central treasury in
whole emeralds (`ems`). Accounts start at zero and are available on first use;
no member-registration sweep or new Discord roles are required. `/bank accounts`
also opens accounts for all registered lands. Existing purchases are not charged
retroactively and no opening funds are invented.

| Command | Access and effect |
| --- | --- |
| `/bank public` | Anyone can post this week's banner account and the central treasury balance in the channel |
| `/bank public period:all` | Show accumulated sales since the opening week and today's outstanding liability |
| `/bank balance` | Read your personal balance |
| `/bank balance land_name:Coppercross` | Owners/officers read their settlement; administrators may read any |
| `/bank statement` | Read dated entries, authorising user, reasons and running balances; same account selectors as balance |
| `/bank deposit amount:100 reason:Received emeralds land_name:Coppercross` | Administrator credits a verified deposit |
| `/bank withdraw amount:20 reason:Approved withdrawal member:@Name` | Administrator debits an approved withdrawal; insufficient funds are rejected |
| `/bank accounts page:1` | Administrator directory of settlement, opened personal and treasury accounts |
| `/bank treasury` | Administrator treasury balance and statement |

Use one account selector at a time: `member`, `land_name`, or administrator-only
`account_id`. Deposits and withdrawals require an explicit target and reason.
Discord Administrator permission is required; the configured staff role, Hands,
Tribunes and land officers cannot adjust balances. Personal and settlement balances, statements, and administrator replies are private.
Deposits/withdrawals record an administrator's decision and do not move Minecraft
items. The application preserves journal entries; correct mistakes with a new
authorised adjustment explaining the original transaction.

`/claim buy payment:bank` immediately transfers the complete purchase price from
the settlement account to the central treasury. Only the current land owner can
purchase. Existing approval, weekday and weekly-limit checks still apply. The
price is the approved quantity multiplied by the per-block tier price at checkout
(not progressive pricing across the batch). The private receipt shows the amount
and settlement balance after payment. A free purchase needs no funds.

Omit `payment`, or choose `manual`, to retain the manual-payment workflow with no
bank debit. Reserve and leftover checkouts also offer bank transfer. Rotation and auction purchases use manual payment.
Personal funds are never used automatically for land purchases. A shortage or
database error leaves balances, approvals, purchases, chunks and the delivery
ledger unchanged. Retries of the same interaction return its original receipt.
Delivery still needs to be confirmed separately after the items arrive.

In weekly queue mode, owners and registered members can choose **My settlement
→ Request claim banners** on the pinned panel. Owners can also start the same
request from **Member management**. Choose the purpose and, if the server allows
more than one banner per request, enter the quantity. The receipt links to the queue.
After a weekly purchase, **Request next week’s banners** lets the settlement
join the queue ahead of the Monday UTC reset. **View delivery** shows its existing handover.

Owners can open **My settlement → Other banner purchases** on the pinned panel.
Choose an available reserve or leftover banner, select how to pay, then review
the settlement, price and payment method before choosing **Confirm purchase**.
Each purchase is for one banner. The available count excludes protected stock.
Only pools with stock for sale have a buy button. Weekly offers have their own
**Review offer** button.

Land accounts follow the stable land ID across ownership changes. Deleting a land
or using `/sunset nuke` does not delete its bank history or money; administrators
can inspect and reconcile the archived account using `account_id`. Reusing the
same land name creates a separate zero-balance account. Personal accounts also
remain recorded after a member leaves.

Storage is created on startup in the private, RLS-enabled `sunset_bank` schema
(SQLite is supported locally). Balances are sums of journal entries. Short
leader-fenced transactions serialize bank/claim writes per server; a bank payment,
treasury credit, purchase, chunk allocation and delivery obligation commit together.
Administrator adjustments accept 1–1,000,000,000 ems per entry; balances are capped
at 1,000,000,000,000 ems, and claim receipts at 2,000,000,000 ems. No new environment
variables are needed.

## Public banner account

By default each server books **7 banners every Monday UTC**. Unsold banners
carry forward, and the bot catches up missed weeks after a restart. At the default creation cost of
37 emeralds, seven unsold banners represent a **259-emerald liability**. An approved
purchase of two clears 74 emeralds of that liability and leaves five banners worth 185.
Approvals and delivery entries do not count as sales. The existing
`weekly_blocks` setting changes the quantity starting the following Monday.

| Sale at default cost | Sale price | Result per banner |
| --- | ---: | ---: |
| Full price | 37 | 0 |
| Reduced tier, for example | 7 | −30 |
| Free or strategic | 0 | −37 |
| Reserve, at 1.5× full price rounded up | 56 | +19 |

`/bank public` includes claim checkouts, accepted rotations, winning auctions
at their actual bids, and strategic grants. It totals sale prices, costs and the
result when a sale completes. The bank balance shows actual journal entries.
Manual sales are reported at the agreed price. The report also shows the total
still collectible on tracked manual receipts. Only aggregate figures appear in the channel.

Accounting opens in the deployment week and incorporates that week's recorded
sales at their original prices and quantities. Earlier weeks are outside the
statement. Older normal receipts supply their saved cost. Opening-week sales
without a cost snapshot use the opening creation cost. Eligible sales from
pre-existing reserves or extra allocations can exceed the estimate. They earn
their actual margin and release only the stock on the books. They never consume
next week's production in advance.

`/banner cost` controls both creation cost and full sale price, replacing the
separate historical full-price setting. The public account estimates unsold
liability at the current rate. Sold banners keep their original prices and costs.

## Settling creation costs

Each new normal, leftover or reserve checkout, accepted rotation and winning
auction bid opens a funding record. For a
7-emerald sale the land owes 7 and the central budget covers 30. The split stays
fixed if the land is short. An administrator confirms that funds were spent
through the existing banner tracker. This cash settlement does not release the
weekly liability a second time.

| Command | Purpose |
| --- | --- |
| `/ledger status` | Staff select a settlement and record delivery. Administrators can select an unpaid purchase and confirm pickup with cash or payment alone |
| `/ledger balance land_name:Coppercross` | Owner, officers or staff see that land's payments and deliveries |
| `/ledger history land_name:Coppercross limit:25` | Browse the most recent delivery entries and their complete notes in private |
| `/banner status land_name:Coppercross` | Owner/officers read the land's creation backlog and liabilities |
| `/banner status` | Administrator sees all tracked purchases and total liabilities |
| `/banner show purchase_id:123` | Fixed cost split and recent creation records for a purchase receipt |
| `/ledger deliver land_name:Coppercross blocks:2` | Record two banners delivered. The quantity defaults to one |
| `/ledger deliver land_name:Coppercross blocks:2 cash_receipt:123` | Administrator confirms cash received for purchase #123, records both banners delivered and settles their creation cost |
| `/banner create purchase_id:123 blocks:1 reason:Crafted` | Administrator records actual creation and debits bank funds |
| `/banner create purchase_id:123 blocks:1 reason:Cash received and spent land_payment:physical` | Administrator confirms physical payment of the unpaid land share; treasury funds only its fixed subsidy |
| `/banner cost amount:37` | Administrator sets the creation cost and full sale price. Omit the amount to read it |

All banner replies are private. The creation step accepts partial batches,
rejects quantities already created, and records who acted, when and why. It
destroys the recorded cost rather than transferring it to another bank account.
For manual claims, the default creation step debits the land share from its bank
account and the subsidy from the treasury. Physical-payment confirmation is an
explicit administrator assertion that the land contribution was received and
spent outside the bank. On a manual reserve sale the land pays the full price
and the premium is credited to treasury. The default sale of 56 burns 37 and
credits 19. Physical confirmation means the full payment was received, including
the premium. Never also deposit those same emeralds as new bank funds.

When the buyer hands over the emeralds and takes the banners in the same visit,
staff can open the settlement in `/ledger status`. **Record delivery** updates
its outstanding quantity. Administrators can use **Deliver and collect cash**
for a pickup or **Confirm cash only** when the delivery is already recorded.
The form starts at one banner and shows the selected purchase's price for cash
actions. Submitting it updates the settlement report.

For the slash-command shortcut,
use `/ledger deliver` once for the quantity exchanged. Choose the settlement,
then select its purchase in the optional `cash_receipt` field. The suggestions
show the unpaid quantity and emerald price per banner. A treasury shortage
leaves both delivery and payment open. For a delivery already entered in the
ledger, use `/banner create land_payment:physical` once the cash is received.
Older deliveries identify only the settlement. If they could already cover the
selected receipt, check `/ledger history` before recording any further delivery.

Bank-paid claims have already transferred the land contribution into the
treasury. Creation spends that contribution there, together with the subsidy,
without charging the land twice. Both required balances are checked before any
debit or creation record commits. A shortage leaves the entire batch unchanged;
an administrator can fund the appropriate account or record fewer banners.

`/bank balance` and `/bank treasury` show pending creation liabilities and bank
funding needed. These are obligations, not reserved funds. Costs and subsidy
splits are frozen at checkout; later config, ownership or tier changes do not
rewrite them. Creation records and obligations survive land deletion.

**Bank paid** counts banners paid at checkout or debited from the settlement
bank at creation. **Manual payment due** counts the banners and emeralds still
owed by the settlement, including any premium. **Physical payment confirmed**
counts banners settled at delivery using `cash_receipt` or through `/banner create land_payment:physical`.
Free banners have a zero settlement liability. Payment counts include delivered banners.

For example, two manual banners at 7 ems each leave 14 ems to collect, even
after both are delivered. Confirming one at creation clears 7 ems. Older
delivery entries without payment evidence appear as unverified. The public
stock estimate, the land's purchase payment and the physical delivery are
tracked independently.
Private tables use the RLS-enabled `sunset_banners` schema alongside the bank.

## Public settlement libraries

For a later library update, let readers select a catalogue from the list, browse
its pages and open a book. Give library managers **Add book** and **Edit this
book** actions that carry the selected catalogue and title into the form.

Each registered settlement can list one public library with a name, location
(coordinates/dimension or directions), description and a catalogue of books.
Everyone in the same Discord server can browse it. These catalogues are separate
from the permission-scoped bot handbooks: they list in-game books, not their full
texts, and do not track loans or move items.

| Command | Purpose |
| --- | --- |
| `/library list page:1` | Browse settlement libraries |
| `/library view land_name:Coppercross page:1` | Read the location and book list |
| `/library search query:History page:1` | Search titles and authors across this server |
| `/library set name:Coppercross Library location:Town square land_name:Coppercross` | Owner/officer/admin registers or updates the library |
| `/library add title:History of Sunset author:Enki copies:2` | Add a public book listing; optional description and land_name |
| `/library edit book_id:123 copies:3` | Update a book's total copies or other details |
| `/library remove book_id:123` | Remove a listing |

Current owners and officers manage their own land; Discord administrators can
manage any land by name or book ID. Omit land_name when you manage exactly one
settlement. Changing ownership or officer appointments changes access immediately.
The staff role alone does not grant catalogue editing access.

Browse results are public channel replies. Editing confirmations are private,
but all saved names, locations and book details are publicly readable on that
server. No mention notifications are sent. Three entries appear per page. Each
library supports up to 500 title/author pairs; duplicate pairs ignore case and
normalise Unicode. Use edit to update copies (0–1,000,000), or distinguish an
edition in its title. Missing authors default to Unknown. A zero-copy listing
remains visible. Updating library details preserves its books.

Deleting a settlement or resetting its land records removes its library and
books; a new land using the same name starts without a catalogue. Storage uses
private, RLS-enabled `sunset_libraries` tables; public means discoverable through
the Discord commands, not anonymously writable through the database API.

## Acclimations and Sunrise honours

Acclimations recognise deeds, with a dated record of the recipient, giver,
amount and story. Appointments and rewards are separate for each Discord server.
All commands reply privately and disable mention notifications; members can
read the shared records using the commands below.

Open **Start here → Honours** for your medal progress and **My deeds** for the
stories behind your awards. Appointed Hands and Tribunes can choose **Give
Acclimation**, select a member, write the deed and confirm the award. A Tribune
sees whether today's award is available and when it resets.

Administrators appoint both ranks with `/acclimation deputize member:@Name rank:hand`
or `rank:tribune`. These are appointments **inside the bot** and do not grant
Discord roles or administrator permissions. An administrator who wants to make
ordinary awards should also appoint themselves as a Hand. Existing Discord role
names do not automatically grant Acclimation authority.

- **Hands:** may issue any number of awards, including multiple Acclimations for
  a deed. Each entry accepts 1–1,000,000 points.
- **Tribunes:** may give exactly **one Acclimation total per UTC day**. Their
  allowance resets at **00:00 UTC**, with no accumulation of unused days.
- **Quests:** Hands and administrators issue quests and approve completion.
  The optional **type** on `/quest create` sets who can earn the fixed reward.
  **General** pays once per member and is the default for existing and new quests.
  **Unique** closes as soon as the first member's completion is approved.
  **Repeatable** pays for each approved deed, including later deeds by the same member.
  Quest awards are separate from Tribune allowances.
  Another official must recognise your own deed or approve your own quest completion.

| Purpose | Command |
| --- | --- |
| Appoint a Hand or Tribune (administrator only) | `/acclimation deputize member:@Name rank:tribune` |
| End an appointment (administrator only) | `/acclimation dismiss member:@Name` |
| List current officials | `/acclimation officials` |
| Audit appointments and dismissals (administrator only) | `/acclimation appointment-history` |
| Recognise a deed | `/acclimation award member:@Name amount:3 deed:Repaired the northern road` |
| Read someone's total and next medal milestone | `/acclimation profile member:@Name` |
| Read the deeds behind their total | `/acclimation history member:@Name page:1` |
| View the honours board | `/acclimation honours` |
| Correct a mistaken award without deleting its story (administrator only) | `/acclimation void award_id:123 reason:Duplicate award` |
| Issue a quest (Hand or administrator) | `/quest create title:Build the monument details:Build the Coppercross monument reward:5` |
| Find open quests / read one | `/quest list` and `/quest show quest_id:123` |
| Approve completion and record the deed (Hand or administrator) | `/quest complete quest_id:123 member:@Name deed:Finished the monument` |
| Close a quest to further completions (Hand or administrator) | `/quest close quest_id:123` |

`/quest list` opens a private interactive quest board, with ten open quests per
page. Select a title from the dropdown to read requirements, reward, issuer and
your own reward status; use Previous, Next, Back to list and Refresh to navigate
the same message. `/quest list query:roads` searches titles, requirements or an
exact quest ID. The type dropdown narrows the board to General, Unique or Repeatable.
**Available to me** includes open repeatable quests and open
quests the reader has yet to complete. Voiding an award corrects the total
and preserves the original completion.
Search and filter choices stay in place when returning from a quest.

Hands and Discord administrators can choose **Create quest** on this board.
Select **General**, **Unique** or **Repeatable**, then enter the title,
completion requirements and reward. Submitting the form opens the new quest.

`/quest show quest_id:123` opens the same detail panel. Its quest_id option now
accepts text so typing a title provides suggestions; selecting one supplies its
ID. Old numeric IDs still work, including closed quests. Titles are navigation
choices inside Discord, not links to public quest messages or external pages.

Navigation reloads current quest and reward data. A closed quest disappears from
the open list and shows its closed state if it was already selected. Menus belong
to the reader, server and channel that opened them and expire after ten minutes
of inactivity. Reopen the board after expiry or a bot restart.

On an open quest, choose **Submit deed** to write what you did and optionally
paste a Discord message link from the same server. **My submissions** on the
board shows your deeds across quests, including closed quests. A returned deed
includes the reviewer's note and a **Revise deed** button. Repeatable quests
accept a separate submission for each delivery, even while earlier ones await review.

Hands and administrators choose **Needs review** on the board, open a deed
and select **Approve** or **Return with a note**. Approval records the submitted
text and awards the displayed Acclimations together. On a unique quest the
first approval closes other pending submissions with an explanation.

The pinned **Start here → Needs my attention** screen links directly to your
weekly banner offers, deeds you can review or revise, and settlement deliveries
you handle as staff. Administrators also see settlements with manual payments
due. After deployment an older panel updates in place the next time someone
uses it. Staff can also refresh it immediately with `/sunset panel`.

On an open quest, Hands and administrators can also choose **Record completion**,
select the player and write their deed. **Confirm reward** records the displayed
amount for that player. On a unique quest the confirmation also closes the quest. Another official must approve
their own contribution. **Close quest** asks for confirmation before ending
future completions. Players can use **View my deed** on an open or closed quest
to read their recorded contribution, its reward and their current total. After
multiple completions, **View my deeds** opens the latest record with buttons to browse older and newer deeds.

Profiles default to yourself. The honours board lists eligibility for the
**Sunrise Copper Medal**: **Third Class at 10**, **Second Class at 30**, and
**First Class at 50**. Awards that cross a threshold flag readiness for a
ceremony. Ceremonies, monuments, items and Discord medal roles remain manual;
the bot provides the totals, names, dates and deed history. Acclimations are
honours rather than a spendable balance.

Voiding excludes an award from totals and medal eligibility but preserves its
original deed, issuer and date alongside the correction. It does not restore a
Tribune's used daily allowance or reopen that member's quest claim. Dismissing
and reappointing a Tribune also preserves the day's usage. Closing a quest keeps
all existing rewards. Rewards and limits are transactional and repeated delivery
of the same Discord interaction cannot create duplicate awards.

Startup creates the tables on SQLite and PostgreSQL. PostgreSQL uses the private,
RLS-enabled `sunset_acclimations` schema, the existing database connection, and
the bot's leader fence. No new environment variables or public API grants are needed.

## Strategic war reserves (Discord administrators)

Start with `/war stock-set location:North Keep hay:7 diamonds:4 blocks logs:3`. Each supplied
material replaces its own balance. Omitted materials keep their previous
balances (zero in a new depot). Location names ignore capitalization and repeated spaces. Use
`/war stock-list` to see balances, or `/war stock-remove` to retire a depot.
Use `/war stock-list location:North Keep` for one settlement's reserves. The
ledger leads with double chests, single chests, stacks and loose remainders;
diamonds and iron use **containers of blocks**. Exact individual-item totals
remain visible in parentheses. For example, 12,000 hay reads **3 double chests +
25 stacks + 32 loose hay**; 31,104 diamonds reads **1 double chest of blocks**.
The stock list shows three depots per page alongside server totals. Select a depot
for its inventory, use **Back to list** to return, or **Refresh** to read current counts.
The location option suggests matching depots as you type.
Only Discord Administrators can use these commands, including reads and
estimates. Replies start private, and each server has its own stock and rules.
Use **Share estimate in this channel** on a conquest, logistics, or targeted
defence estimate to publish its calculation and assumptions. Only the requesting
administrator can share it, within five minutes. Shared posts omit depot names,
on-hand balances, shortages and the private sufficiency verdict. Logistics shares
the calculated space, loads and timing, excluding its inventory manifest.
Sharing preserves the original estimate even if rules or stock change afterwards.
The Share button publishes a public interaction response. If Discord rejects it,
the private error includes its error code and permission guidance, and the button
can be retried. Unconfirmed network failures stay locked to prevent duplicate
posts; check the channel before creating another estimate.

For `stock-set`, `stock-add` and `stock-subtract`, enter hay, diamonds, iron, arrows or logs in
whichever units you counted. A bare number means individual items. A stack
or chest means **full of that one resource**, using the server's current
packing rules. Combine quantities with `+` for a partial chest or stack.

| What you counted at North Keep | Command | Balance after this step (default capacities) |
| --- | --- | --- |
| Initial count: a double chest of hay and two stacks of diamonds | `/war stock-set location:North Keep hay:1 double chest diamonds:2 stacks` | 3,456 hay, 128 diamonds |
| Delivery: three stacks of hay plus five loose bales | `/war stock-add location:North Keep hay:3 stacks + 5` | 3,653 hay, 128 diamonds |
| Used one chest of hay and ten diamonds | `/war stock-subtract location:North Keep hay:1 chest diamonds:10` | 1,925 hay, 118 diamonds |

Use `stock-set` for a recount (specify at least one material; zero clears it).
Add and subtract take any combination of materials and require an existing depot.
If any amount is unavailable or would exceed the depot limit, no balance
changes. A withdrawal to zero keeps the depot listed; `stock-remove`
deletes the depot. Balances are saved as individual items, so changing stack
or chest sizes later does not change stock already recorded.

**Iron and defence.** Iron is recorded in ingots. One block is always nine
ingots. For example, `/war stock-add location:North Keep iron:2 blocks + 5 ingots arrows:1 stack`
adds 23 ingots and, with the default stack size, 64 arrows. For iron, a
bare stack or chest counts ingots; use `1 stack of blocks` or `1 chest of blocks`
for compacted stock. `/war defence location:North Keep` shows transferable
defence: 23 ingots make two whole blocks for **200 defence**, leaving five
ingots. Add `points:250` to see that a third block is needed (four more ingots).
Omit the location to pool iron across depots. The check never deducts iron.
Set the rate with `/war config defence_per_block:125`; the default is 100.

**Diamond blocks** also count as nine individual diamonds. All three stock
commands accept `diamonds:2 blocks + 3`, `diamonds:1 stack of blocks`, or
`diamonds:1 chest of diamond blocks`. A bare stack or chest still means loose
diamonds. Block inputs are converted to individual diamonds for accounting;
diamond blocks do not transfer defence. Freight compacts diamonds and iron into
whole blocks and counts any loose remainder separately, regardless of input units.

**Logs** supply the sticks for diamond axes. The defaults are two sticks per
axe, four sticks per two planks, and four planks per log. Whole crafting batches
are pooled across the group, then rounded up to whole logs. Ten axes need 20
sticks, consuming 10 planks, so bring **three logs** (two planks remain unused).
Use `logs:2 stacks + 3` with any stock command. Configure the recipe with
`sticks_per_axe`, `sticks_per_batch`, `planks_per_batch`, and `planks_per_log`
under `/war config`. Existing depots start with zero logs until counted.

**Arrows** appear in depot balances for accounting only. They do not affect
defence, conquest, transport, or storage estimates. Iron does not change the
time or materials needed to conquer a settlement.

`/war conquerable hp:2400 players:5` compares the required supplies with all
recorded locations. Add `location:North Keep` to check only that depot. With
the defaults, five attackers land 600 hits in 120 volleys. From the first hit
to the last takes **59.5 seconds**. Each attacker needs two axes and four
loaves, consuming **30 diamonds, 7 hay and 3 logs**. The shipment carries **four
diamond blocks (36 diamonds), 7 hay and 3 logs** and leaves six spare diamonds
after crafting at the objective. The stock check covers this whole-block shipment,
so having only 30 diamonds reports a shortage of six. Planning never deducts stock.

Assumptions appear first in each estimate. Resource quantities, including depot
balances, use full stacks, single/double chests and loose remainders; iron and
diamond containers hold blocks. Times use days, hours,
minutes and seconds as appropriate (for example, `1d 2h 15m`). Conquest shows
carrier loads and storage for hay, logs and diamond blocks. Axes and bread are
crafted at the destination and are not freight options.

**Time from depot to objective.** Add `travel_minutes` (one way) to either
`/war conquerable` or `/war logistics`. For example,
`/war conquerable hp:2400 players:5 location:North Keep mode:donkey travel_minutes:12`
shows 10 min loading + 12 min travel + 10 min unloading = **32 min until
supplies are ready**. With 59.5 seconds of combat, that's **32 min 59.5 s
from loading to conquest**, assuming the attack starts once all supplies arrive.
Omitting travel time skips route timing; entering zero still includes handling.

Loading and unloading default to **10 minutes each** per convoy trip. Set
them independently with `/war config loading_minutes:5 unloading_minutes:3`;
zero and fractional minutes are supported. Trips are **calculated**, not entered.
Choose `mode:donkey` (default), `mode:chest_boat`, or `mode:chest_minecart`.
Donkey/boat modes default to one carrier; set `carriers:2` for two travelling
together. Trips = cargo slots divided by total convoy slots, rounded up. Each
outbound trip loads and unloads once, with return travel between trips only.
Enter the one-way travel time for your chosen transport mode.

Chest minecart mode assumes a prepared rail route and enough carts to send all
cargo in **one dispatch**, with no returning carts needed. The bot calculates
the cart count (27 slots each by default); omit `carriers` in this mode. Loading
and unloading apply once to the whole dispatch. These are planning assumptions,
not a simulation of rail throughput or individual cart launch times.

For 55 cargo slots, one donkey needs four trips; one chest boat needs three;
two donkeys need two; rail needs three chest minecarts in one dispatch. At 12
minutes one way and default handling times, those take **2h 44m**, **2h**, **1h
16m**, and **32m**, respectively. With pooled stock, timing starts after supplies
are assembled at departure; collection from other depots is excluded.

Use `/war logistics location:North Keep` for the space and loads needed to
move that depot's hay, logs, diamond blocks and iron blocks (plus loose remainders). Omit the location for the
minimum if all depots are consolidated. Each slot holds up to **64 of one
item**: 960 hay fills 15 slots, but 960 hay **and one diamond** needs 16.
That's **two trips with one donkey or one trip with a chest boat**, and fits in **one single
chest** (16 of its 27 slots). With no cargo, all estimates are zero.

| Carrier or storage | Default slots | Hay if filled with hay only |
| --- | ---: | ---: |
| Donkey | 15 | 960 |
| Boat with chest | 27 | 1,728 |
| Minecart with chest | 27 per cart | 1,728 per cart |
| Single chest | 27 | 1,728 |
| Double chest | 54 | 3,456 |

One load means one carrier making one trip. `/war conquerable` sizes the
shipment of **hay, logs and whole diamond blocks**, rounding diamonds up to a
whole block. The five-attacker example occupies three slots and fits on one
donkey. `/war logistics` packs all recorded stock exactly; full blocks and loose
diamonds/ingots occupy separate slots, with no rounding up of stock. To change
capacities, use `/war config` with `stack_size` (1–64), `donkey_slots`,
`chest_boat_slots`, `chest_minecart_slots`, `chest_slots`, or `double_chest_slots`.

Use `/war config` to see the current rules or, for example,
`/war config rehit_seconds:0.75 axe_durability:80` to update just those values.
Every value below is configurable per server:

| Axe and attack | Default | Food | Default |
| --- | ---: | --- | ---: |
| Diamonds per axe | 3 | Loaves per hay bale | 3 |
| Durability (hits per axe) | 60 | Hunger restored per loaf | 3 |
| Damage per hit | 4 HP | Hits per hunger charge | 5 |
| Delay between hits | 0.5 s | Hunger lost per charge | 0.5 |

The estimate splits hits as evenly as possible among simultaneous attackers.
The first volley lands immediately. Each attacker starts with fresh axes and
is provisioned to replace the hunger lost after each complete group of hits;
partial groups incur no charge. Axes and loaves round up **per attacker**.
Loaves from a bale can be distributed across the group. Combat time excludes
travel and cargo handling, which are shown separately when requested. Neither
estimate includes crafting, missed hits, eating time, or existing equipment or food.

Storage is created during normal bot startup on both SQLite and PostgreSQL.
On PostgreSQL the bot owns two RLS-enabled tables in the private `sunset_war`
schema; no public Data API access or new environment variables are required.

## Render failover

Two Render web services can share the same Discord token and Supabase database.
Set `FAILOVER_ENABLED=true` on **both**. Only the elected leader connects to
Discord, loads the cogs and runs scheduled jobs. A standby serves HTTP and waits.
There is no automatic failback: a healthy backup stays leader.

## Deploy the pair

1. Deploy this version to the main service first. Do not start a second copy
   while the main service is still running the old, uncoordinated code.
2. Use Python 3.11 or newer. Build: `pip install -r requirements.txt`.
   Start: `python bot.py`. Render health check path: `/health`.
3. In both services set the same `DISCORD_TOKEN`, PostgreSQL `DATABASE_URL`,
   `BOT_GROUP=sunset` and `FAILOVER_ENABLED=true`. SQLite cannot coordinate
   services. Use the existing Supabase database so the bot keeps its data.
4. Give each service a stable, unique ID: `BOT_INSTANCE_ID=render-a` on the
   primary and `BOT_INSTANCE_ID=render-b` on the backup. Each process also gets
   an internal unique ID, so overlapping deploys cannot share ownership.
5. Create the backup in a **different Render region**. It may be in your second
   account/workspace; the code does not depend on which account owns it.
6. Check `/status` on both once during setup. Expect one `leader` and one
   `standby`. The leader's `/ready` becomes HTTP 200 after Discord is connected
   and a read-only REST probe succeeds. Standby `/ready` returns 503 by design.

Copy the **Session pooler** connection string from Supabase's Connect dialog
for IPv4 connections; include `sslmode=require` (or configure `verify-full` with
the Supabase CA). This code disables asyncpg's statement cache for compatibility
with transaction pooling too. It uses transaction-level locks, not session
advisory locks. [Supabase connection documentation](https://supabase.com/docs/guides/database/connecting-to-postgres)

The server DB user must own/create the control tables and bypass their RLS
(the usual Supabase `postgres` server connection does). The code creates only
`bot_leases` and `bot_instance_cooldowns` for coordination and enables RLS without
public policies on them. Never put the DB password or bot token in the repository.
The environment template is [`.env.example`](.env.example); it is not auto-loaded.

## Cold standby with UptimeBot or another hosted monitor

Use the [Supabase cold-standby setup](supabase/COLD_STANDBY.md) to avoid keeping
the backup awake. Supabase Cron pings only the leader and wakes a candidate
when needed. Point the uptime monitor at the included read-only Supabase health
endpoint; monitoring it never wakes either Render bot. No third always-on
service or Render API key is required.

The scheduler/health endpoint must be installed separately using that guide.
They are not activated by deploying the Python bot. Do not also run the Python
watchdog below or retain direct uptime monitors on either Render service.

## Other hosting options

**Warm:** keep pinging `/health` on both services from your existing pinger.
The backup stays awake but disconnected from Discord. After a crash it can
acquire the lease within about 90–100 seconds. Detected failures can release
sooner, after shutdown. Both services consume running hours.

**Cold with a Python host:** run `python watchdog.py` on an independent machine
with the same dependencies, `BOT_GROUP`, database access and this mapping:

```text
BOT_SERVICES={"render-a":"https://PRIMARY.onrender.com","render-b":"https://BACKUP.onrender.com"}
WATCHDOG_DATABASE_URL=your-Supabase-Postgres-connection-string
```

Remove unconditional pings to both bot URLs. The watchdog reads Supabase every
minute, pings only the current lease holder, and wakes an eligible service when
there is no valid lease. It alternates wake attempts if a service cannot start.
The database election remains the authority; a pinger cannot force two leaders.
The same logic can be integrated into an existing Python pinger by constructing
`watchdog.Watchdog(pool, services, group)` and calling `await watchdog.tick(session)`.
Give its aiohttp session a finite timeout, such as 20 seconds.

Render says free services sleep after 15 minutes without inbound traffic, take
about a minute to wake on HTTP, and use no free instance hours while asleep.
There is **no application sleep switch** here: Render controls spin-down.
Visiting or monitoring the backup URL wakes/keeps it awake. A cold failover can
take several minutes (lease expiry, watchdog interval, wake-up, Discord login).
Verify actual sleep behavior in the Render dashboard before relying on the
hour savings. [Render free service documentation](https://render.com/docs/free)

There is a 750-hour allowance per workspace per month. Two continuously running
services in one workspace exceed it; cold standby still has startup and overlap
hours, so it is not a zero-overhead guarantee. Region affects the shared outbound
IP ranges; a second account alone does not provide an independent IP range.
[Render outbound IP documentation](https://render.com/docs/outbound-ip-addresses)

### Notifications when neither service is healthy

On the watchdog host, optionally set:

- `HEALTHCHECKS_URL`: a Healthchecks ping URL, called only after a healthy leader
  and its HTTP server are verified. Configure a one-minute period and a generous
  grace period (for example five minutes) in Healthchecks and enable email alerts.
  This also detects a dead watchdog.
- `ALERT_WEBHOOK_URL`: an independent notification endpoint accepting JSON
  `{"text":"..."}`. The watchdog sends one outage notification after five minutes
  without a verified healthy leader, and one recovery notification. Use a
  non-Discord delivery service. No alerts are sent unless you configure a URL.

`WATCHDOG_DATABASE_URL` may use a dedicated read-only DB role granted SELECT on
the two control tables. Because RLS is enabled, that role also needs SELECT RLS
policies; a table owner connection works for initial setup. Do not grant the
watchdog INSERT/UPDATE/DELETE access.

## Failure behavior and limits

- A 90-second Postgres lease renews every 20 seconds. Acquisition, renewal and
  release check process identity and generation, using the database clock.
  An expired lease cannot be renewed.
- Every application SQL operation checks ownership in a transaction and holds a
  shared row lock until that operation finishes, excluding takeover during it.
  A separate watchdog thread kills a stuck process before its local lease safety
  deadline. If Supabase is unreachable, the leader stops; safety takes priority
  over availability.
- IP-block HTML/Cloudflare 429 responses during login, command sync or command
  errors request failover. A read-only Discord REST probe every minute also
  catches failures swallowed by background tasks. The affected instance has a
  persistent cooldown of at least 30 minutes, respecting a longer Retry-After.
  A restart cannot clear that cooldown.
- Ordinary JSON 429 responses defer probes and retain Discord's retry behavior.
  Login rate limits retain the lease while waiting. They do not trigger region
  hopping to bypass token limits.
- Three failed REST probes, a 90-second gateway outage, or failure to become
  ready in 120 seconds causes shutdown and a cooldown. Cleanup closes Discord,
  unloads cogs and cancels outstanding tasks before releasing the lease.
  The process exits with code 1 so Render restarts it with fresh Discord state;
  during cooldown it waits as standby.
- `/health` is liveness, not bot readiness. `/status` reports role, lease,
  DB connectivity and last successful Discord REST probe; `/ready` returns 503
  unless this instance can serve. These endpoints expose no credentials.
- This is failover, not exactly-once processing. An interaction or multi-step
  scheduled job interrupted by a crash can be partly applied. Discord messages
  already in flight cannot be revoked; review interrupted distributions/auctions
  before retrying them. Pending rotation offers are not automatically resumed.
  Supabase and Discord remain shared dependencies.

To test deployment, stop the current leader in Render and verify the other
service takes over and responds to a command. Restart the old leader: it should
remain standby. For cold mode, let the standby actually sleep, then repeat.
Use simulated responses in automated tests; do not deliberately provoke an IP ban.

## Development checks

```text
python -m unittest discover -s tests -v
node --test tests/test_health_endpoint.mjs
```

Postgres integration tests require `TEST_DATABASE_URL` pointing to a **disposable
test database**, not Supabase production. They exercise concurrent election,
expiry, cooldown, stale-owner fencing and lock ordering. Without that variable,
those tests are explicitly skipped.
The Supabase scheduler SQL tests use real Postgres with a stubbed `pg_net`
queue/response adapter; they do not make external requests. The Edge handler is
tested locally with mocked Supabase responses. Hosted scheduling, deployment
and Render sleep/wake behavior still require the deployment smoke test.
Single-instance development still works with `FAILOVER_ENABLED=false` (default)
and SQLite.
