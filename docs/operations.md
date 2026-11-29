# Operating Wearstack

How to deploy, back up, restore and update the production stack. Everything here was exercised
end to end, including a full disaster drill (see "Restore drill").

## Deploy

1. A Linux server with Docker and Docker Compose, and a DNS name pointing at it.
2. Copy `.env.production.example` to `.env.production` and fill it in:
   - `POSTGRES_PASSWORD`: a long random password.
   - `JWT_SECRET`: `openssl rand -hex 32`. The app refuses to start in production with the dev default.
   - `DOMAIN`: your hostname (e.g. `shop.example.com`). Caddy fetches and renews a Let's Encrypt
     certificate automatically; ports 80 and 443 must be reachable. Use `:80` only behind another
     TLS terminator (then also set `COOKIE_SECURE=false` if that terminator speaks HTTP to it).
3. `docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build`
4. Open `https://<DOMAIN>`: the first visit runs the setup (business, GSTIN, first store, owner).

What it runs: `db` (Postgres, not exposed), `backend` (non-root, migrations run on start; no API
docs in production) and `web` (Caddy: the app at `/`, the API under `/api`, security headers).
Only ports 80 and 443 are published. Data lives in the `pgdata` and `media` volumes.

## Before you bill a real customer

- Enter your **GSTIN** (Stores page). Billing is blocked until the business or the store has one.
- Enter your **GST rates** (Products page). None are built in. Confirm the rates, the price
  slabs, and whether a slab is judged before or after discount (`GST_SLAB_BASIS`) with your
  accountant.
- Take a backup and **try a restore** (below) before relying on it.

## Backups

`scripts/backup.sh` writes a verified Postgres dump and a tar of uploaded images into `backups/`
(owner-readable only: they contain customer and financial data) and deletes files older than
`KEEP_DAYS` (default 14). It refuses to keep a dump it cannot read back.

Nightly at 02:30, as root's crontab:

    30 2 * * *  cd /opt/wearstack && ./scripts/backup.sh >> backups/backup.log 2>&1

A backup that lives only on the server dies with it. Copy `backups/` off the machine (another
server, object storage, an external disk) and keep at least one copy there.

## Restore

    ./scripts/restore.sh backups/wearstack-db-<stamp>.dump backups/wearstack-media-<stamp>.tar

It asks you to type `restore` (or pass `--yes`), stops the app, replaces the database and images,
and starts the app again. Afterwards check the latest invoice number and a stock level.

### Restore drill

Done once against the production stack, and worth repeating on a spare machine before go-live:
create data (a sale, stock, an uploaded image), back up, destroy the containers **and volumes**,
bring up an empty stack, restore. Verified: same store, same stock, the same invoice, the image
byte-for-byte identical, the append-only protections on sales and the ledger still enforced, and
the next invoice continuing the sequence with no gap or duplicate.

## Updating

    git pull
    ./scripts/backup.sh
    docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build

Migrations run automatically when the backend starts. Roll back by restoring the backup you took.

## People and access

There is **no self-signup**. Accounts are created only by an administrator, on the **Admin** page
(Owners have it by default; any role with the *user:write* permission can use it).

- **Add a person:** name, email, role, stores and a temporary password (use *Generate*). The password
  is shown **once**; share it securely. The person must choose their own password the first time
  they sign in, and the server refuses everything else until they do.
- **Reset password:** sets a new temporary password, signs the person out of every device at once,
  and again requires them to choose their own at next sign-in.
- **Sign out everywhere:** ends all of a person's sessions immediately, including ones already open
  (use it for a lost phone, a shared PC left signed in, or someone who has left). They can sign in
  again unless they are also deactivated. Deactivating also ends sessions immediately.
- **Activity:** a readable log of who did what (people and access, roles, stores, sales, stock,
  offline sync), by name.
- **Safeguards:** only an Owner can give or change the Owner role, the business always keeps an
  active Owner, and nobody can deactivate themselves.
- **Not built yet:** email invitations and "forgot password" by email. For now an administrator
  resets the password.

## Returns, exchanges and credit notes

Open **Returns**, find the sale by invoice number (printed on the receipt), customer name or phone,
choose the quantity of each line to take back, then settle:

- **The refund is the price the customer actually paid** on that invoice line (after any discount),
  at the GST rate printed on that invoice, never today's price. Returning a line in several parts
  adds up to exactly the line's total.
- Every return gets a numbered **credit note** with a PDF, in its own gap-free series (for example
  `CMAIN/2627/00001`). The original invoice is never edited.
- Mark damaged goods **not restocked**: they are refunded but do not go back on the shelf, and the
  shop keeps the loss in its cost of goods. Restocked goods go back through the stock ledger.
- **Exchange:** tick *This is an exchange*, add the replacement goods. The credit note is set
  against the new invoice; the customer pays any difference, or is refunded if the new goods are
  cheaper. Refunds can be cash, UPI or card (UPI and card need the reference), split if needed.
- A return can never refund more than was paid, and the same item cannot be returned twice, even
  from two tills at once.
- Sales older than the return window (30 days; `RETURN_WINDOW_DAYS`) need a manager (the
  `return:override` permission).
- Returns need a connection, as they change stock and the invoice records.

## Cash register

Each store has one drawer. **Register** shows the open shift: opening float, cash sales, pay-ins,
pay-outs, cash refunds and the **expected cash**, all worked out from the records. At closing, enter
the cash counted; a difference must be explained in a note and is kept with the shift. A closed
shift cannot be changed. Only cash counts: UPI, card and credit-note payments never enter the
drawer. A sale synced from an offline till counts in the shift that is open when it reaches the
server.

## Stock intelligence, expenses and profit

**Reports > Stock ageing / Dead stock / Size & colour / Reorder.** Age is the days since a line
last sold (or since it first arrived, if it never sold): the system keeps no per-batch arrival
date, so this is an approximation that answers "which lines are going nowhere?". Dead stock lists
lines with no sale for 30-365 days, biggest cash tied up first. Size & colour is net of returns.
Reorder suggestions are `sales per day x cover days - stock on hand`; they are a prompt to
review, not an order, and know nothing about seasons or supplier minimums.

**Expenses** (rent, salaries and so on) are recorded per store and date. They are never edited or
deleted: a mistake is voided with a reason. **Profit and loss** is net sales (before GST, net of
returns) minus cost of goods minus expenses. It is only as good as the cost prices on your
products. Expenses are sensitive, so only Owners get them by default; grant `expense:read` /
`expense:write` through a custom role.

## Loyalty points and segments

Customers earn 1 point per Rs.100 paid (change with `LOYALTY_POINTS_PER_100`) and a point is worth
Rs.1 when spent (`LOYALTY_RUPEES_PER_POINT`). At the till, choose the customer and enter points to
spend: they pay part or all of the sale, and no points are earned on the part paid with points.
Spending points needs a connection (the balance lives on the server). A return takes back the
points the returned goods earned, never below zero. Managers can adjust points by hand, always with
a reason. Every change is in an append-only ledger.

Customers are grouped automatically into **high value, repeat, new, lapsed and never bought**
(Customers > Segments). The thresholds are settings: `SEGMENT_LAPSED_DAYS` (90),
`SEGMENT_HIGH_VALUE_RUPEES` (10,000 over 12 months, net of returns), `SEGMENT_REPEAT_ORDERS` (2).

## Campaigns (WhatsApp)

Campaigns > New campaign: choose a segment and write the message (`{name}` becomes the first
name). Only customers who **agreed to receive offers** and have a phone number are included, and
the screen says how many were left out. Every message ends with how to opt out. Until a WhatsApp
Business API provider is connected, each recipient gets a click-to-chat link with the message ready
(and a CSV export); send it, then mark it sent. Anyone who opts out in the meantime (Customers >
History > "Record that they asked to stop") is held back automatically. Consent changes are kept
in an append-only history. Marketing messages to people who have not agreed can breach WhatsApp's
rules and Indian telecom/consumer regulations: keep the consent flag honest.

## Offline selling

Each till (a browser that has signed in once) keeps a copy of the catalogue, prices, barcodes,
stock and customers on the device, and can keep selling when the internet or the server is down.

- **Provisional receipts.** An offline sale gets a receipt like `OFF-A1B2-0007`. It says plainly that
  it is **not a GST tax invoice**. The numbered tax invoice is issued when the sale reaches the
  server (normally within seconds of the connection returning). Confirm with your accountant that
  handing a provisional receipt to the customer is acceptable for how you trade (plan item D6).
- **Syncing.** Queued sales are sent automatically when the connection is back, oldest first, and
  retried with backoff. A sale is never lost and never booked twice, even if the connection drops
  halfway through a request. A sale is dated when it really happened; its invoice is numbered when
  it syncs. Reports use the sale date.
- **Stock and prices.** A till will not sell more than the stock it knows about (its copy, less what
  it has already sold offline). If stock turns out to be short on the server (for example another
  till sold the last item), or a price changed, or the product was deactivated, or the sale is more
  than 7 days old, the sale is **held as a conflict** and nothing is booked. A manager decides on
  the **Sync** page: *Accept* books it as the customer was charged (a stock shortfall is corrected
  with a visible, reasoned stock adjustment; stock never goes negative), *Reject* voids it (a note
  is required), *Try again* re-runs it (for example after receiving stock).
- **How old a copy may be.** The catalogue refreshes about every 10 minutes while online. A till
  warns after 24 hours without a refresh and stops offline selling after 72 hours
  (`OFFLINE_WARN_HOURS`, `OFFLINE_BLOCK_HOURS`, `OFFLINE_MAX_SALE_AGE_DAYS`).
- **Opening with no connection.** The app is installable and loads from the device. A till that was
  signed in can reopen offline as the remembered user and sell. Anyone using that device offline
  acts as that user, so sign out on shared or unattended devices: signing out forgets the user but
  keeps unsent sales, which are sent after the next sign-in. The connection badge in the top bar
  and the **Sync** page show what is waiting.
- **Not available offline:** returns, purchases, stock changes, reports and administration.
- **Updates** never reload the app in the middle of a sale: a banner offers "Reload now".

## Things to know

- Sales, invoices, payments and the stock ledger cannot be edited or deleted, even with SQL.
  Corrections are new documents: returns, refunds and credit notes.
- Reports are net of returns. A credit note counts on the day it is issued (as GST does), not on
  the day of the original sale. Cost of goods is reduced only for returned goods that went back on
  the shelf. "Gross margin" excludes expenses.
- Login attempts are not rate limited yet; put the app behind a firewall or a rate-limiting
  proxy if it is exposed to the internet.
