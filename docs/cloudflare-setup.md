# Cloudflare setup: the editor's part

This guide prepares a **free** Cloudflare account for the magazine archive. You do a few
things in the Cloudflare website. The lead does the rest from the terminal.

- **Where:** the Cloudflare dashboard, [dash.cloudflare.com](https://dash.cloudflare.com), in
  your normal web browser. You don't need to install anything.
- **Time:** about 25 to 35 minutes (Parts A to G). The optional token in Part H takes about
  10 more minutes, later.
- **Checked against Cloudflare's own documentation on 18 December 2026.** Menu names change
  from time to time. If a button is named a little differently, pick the closest match. If
  something looks very different, stop and ask the lead.

## What each piece does

| Cloudflare product | What it does for us | What it costs us |
| --- | --- | --- |
| **Workers** | Serves the website, and runs the small program that hands out PDFs and answers searches | Free plan |
| **R2** (file storage) | Holds the web copies of the edition PDFs (about 200 MB). The bucket stays **private**. Readers can only reach it through our Worker | Free allowance; needs a payment method on file (see Part D) |
| **D1** (database) | Holds the search index (about 50 MB) | Free plan |

## Before you start

- **An email address the magazine will keep for years.** It owns the account and receives
  the billing emails and usage warnings. A shared or role address is better than one tied to
  one person.
- **Your phone or this Mac's Touch ID**, for 2-step login.
- **A payment card or PayPal**, for Part D only. With our expected usage nothing should be
  charged, but Cloudflare won't switch R2 on without a payment method.
- **Be at the Mac where the lead runs the commands** for Part G, so the final login approval
  opens there. (If you can't be, Part G has another way.)

---

## Part A: Create the account (5 minutes)

1. Open the sign-up page: <https://dash.cloudflare.com/sign-up>.
2. Enter the **Email** and a strong, new **Password**. Keep it in a password manager.
3. Select **Create Account**.
4. Open the email from Cloudflare (check Spam too) and select the verification link. Log in
   again if asked.
   - No email? In the dashboard, open **My Profile**. Next to **Email Address**, select
     **Send verification email**. If your address shows `(verified)`, you're done.
5. If Cloudflare offers to **add a website or domain**, skip it. The domain is a separate,
   later decision (see "Later" at the end).

**Please use email and password, not "Sign in with Google / Apple / GitHub".** Signing in
through one of those:

- ties the magazine's account to that one personal Google, Apple or GitHub login;
- leaves the account with **no Cloudflare password**, which Part H needs. Cloudflare's fix is
  **Forgot Password** to set one;
- with Apple's **Hide My Email**, the password reset doesn't work at all, and Cloudflare's
  only workaround is a second account.

If you've already signed up that way, tell the lead before Part H.

## Part B: Turn on 2-step login (recommended, 5 minutes)

This protects **your login** to Cloudflare. It doesn't affect people who read the site.
Cloudflare may also prompt you at login to turn on email 2-step login. That's fine to accept.

1. Top right of the dashboard: open the profile menu, then **My Profile**, then
   **Authentication**.
2. Under **Two-Factor Authentication**, select **Set up**.
3. Add at least **two** methods, so you can still log in if you lose one:
   - **Security Key Authentication**, then **Add**. You can use this Mac's **Touch ID** here.
   - **Mobile App Authentication**, then **Add**. Scan the QR code with an authenticator app.
   - **Email Authentication**, then **Enable**.
4. When the **backup codes** appear, select **Download** or **Print**. Keep them somewhere safe
   and offline, not in chat or email.

Your email address must be verified (Part A step 4) **before** you do this. Otherwise you can
lock yourself out.

## Part C: Choose the `workers.dev` name (3 minutes)

Every Cloudflare account gets one free web address ending in `workers.dev`. The site will
first go live at:

```
https://ssbmagazine.<your-subdomain>.workers.dev
```

The first part, `ssbmagazine`, is the site's name in the project settings. It's the same
name the code already has on GitHub. It's public too, and it stays unless you ask otherwise.
If it should change, add the name you want to your reply in Part G. The lead changes it
before the first deploy.
**You pick `<your-subdomain>`**, once, for the whole account.

**This is a public name.** Until a domain is attached, it's the address people will see and
share, maybe for months. It raises the same "whose site is this?" question as the domain, so
choose it with that in mind. Some ways to weigh it:

- **A plain, descriptive name that claims no organisation**, for example
  `telugu-magazine-archive`. It's the safest choice while the domain question is open. The
  address would then be `ssbmagazine.telugu-magazine-archive.workers.dev`.
- **The project's existing public name**, `ssbmagazine`. It adds nothing new, but the address
  then repeats itself: `ssbmagazine.ssbmagazine.workers.dev`.
- **A name with an organisation's name in it.** Only if that's already agreed. It carries the
  same politics as the domain.

Whatever you choose:

- **Make it permanent.** Use no person's name and nothing tied to a year, a test or a team.
  The name is part of every address. If you change it later, saved links and bookmarks point
  to the old address.
- **Allowed characters:** lowercase letters, digits and hyphens. It can't start or end with a
  hyphen. Keep it short.
- If the name is taken, try a close variant.
- It **doesn't** commit you to any domain.

Good to know: Cloudflare describes `workers.dev` as meant for "personal or hobby projects that
aren't business-critical", and recommends your own domain for a production site. Every visit to
a `workers.dev` address also goes through a browser check that can't be turned off. So
`workers.dev` is fine to launch on. Attaching your domain, when you've decided, is the
long-term home.

Steps:

1. Open **Workers & Pages**:
   <https://dash.cloudflare.com/?to=/:account/workers-and-pages>.
   If you see a "get started" or "create application" screen, **don't create anything**.
2. Find **Your subdomain** (in the account details area, usually on the right) and select
   **Change**.
3. Enter your chosen name and save.
   - Cloudflare may already have filled in a name for you, sometimes based on your email.
     Replace it with your choice.
   - If you can't find **Your subdomain**, skip this step. Send the lead the name you want.
     Wrangler, the lead's command-line tool, asks for it on the first deploy.

## Part D: Turn on R2 on the free plan (10 minutes)

1. Open **Storage & databases**, then **R2**, then **Overview**:
   <https://dash.cloudflare.com/?to=/:account/r2/overview>.
2. Go through the **checkout** to add an R2 subscription to the account. Cloudflare's docs
   call this "complete the checkout flow". The R2 plan has no monthly fee. You only pay for
   usage above the free allowance (see the limits table below).
3. When asked for a **payment method**, add one:
   - **Card:** Visa, Mastercard, American Express, Discover or UnionPay. Your bank may ask
     for a one-time code (3D Secure).
   - **PayPal**, or a wallet (Apple Pay, Google Pay, Link).
   - Cloudflare's prices and alerts are in **US dollars**. Make sure the card allows
     international online payments.
   - You may be asked whether the account is **personal or business**, for tax. Answer
     truthfully. If the magazine wants invoices in its own name, choose business and fill
     in its details.
4. Confirm. R2 now shows as available. **Stop there.** Specifically:
   - **Don't create a bucket.** The lead creates it from the terminal, with the right name
     and settings.
   - **Don't** select **Manage** next to **API Tokens** on the R2 page. Those are storage
     access keys and we don't need them.
   - **Never** enable **Public Development URL** (`r2.dev`) or add a **Custom Domain** to a
     bucket. Either one would make the PDFs public and bypass the site.

Two things to know about the payment method:

- Cloudflare **may place a small temporary hold** on the card to check it. This hold isn't a
  charge.
- **Keep the payment method valid** (watch the card's expiry date). If a check fails,
  Cloudflare can suspend R2. The PDFs would stop loading, and after 30 days the stored copies
  could be deleted. The masters are safe offline either way. The site would just break.

## Part E: Set a spending alert (3 minutes)

R2 has **no hard spending cap**. Cloudflare can't be told "never charge more than X" for R2.
Instead, set an email alert:

1. Open **Billing**: <https://dash.cloudflare.com/?to=/:account/billing>. It's under
   **Manage Account**.
2. Select **Billable Usage**, then **Create budget alert**.
3. Fill in:
   - **Alert name:** `Any Cloudflare charge`
   - **Budget threshold (USD):** `1`
   - **Email recipients:** the account email. Add one more trusted address if you want.
4. Select **Save**.

Notes:

- Cloudflare's docs say budget alerts are for "pay-as-you-go" accounts. If you don't see
  **Billable Usage** or **Create budget alert** after Part D, skip this part. Tell the lead,
  who will check usage weekly instead.
- **Spend Management** (also under Billing) can set hard limits, but only for paid Workers
  and Durable Objects. On the free Workers plan there is nothing to set there, and it doesn't
  cover R2.
- The other alert type, **Notifications**, then **Billable Usage**, needs a paid website plan.
  Ignore it.

## Part F: Workers and D1 need nothing from you

- **Workers:** every account starts on the **Workers Free** plan. There's nothing to switch on.
- **D1:** included in Workers Free. There's no checkout and no switch.
- If the dashboard offers **Upgrade to Workers Paid** ($5 a month), **skip it**. We don't
  need it now.

## Part G: Tell the lead, then approve one login (2 minutes)

1. Send the lead **only** this:

   > Done. Subdomain: `<the name you chose>`. Budget alert: set / not shown.

   Only if the first part of the address should change (Part C), add:
   "First part: `<the name you want>`."

   **Never** put passwords, backup codes, card details, one-time codes or tokens in chat or
   email.
2. The lead will then run `wrangler login` on **the Mac where the project lives**. A tab
   opens in that Mac's **default browser** (the one links open in) on the Cloudflare
   website, asking you to **allow Wrangler** to access the account. The approval has to
   happen in that browser on that Mac. Approving it anywhere else doesn't reach Wrangler.
   - Approve it **only** when the lead has just told you to expect it.
   - Check that the address bar starts with `https://dash.cloudflare.com/`.
   - If it asks you to log in, log in there with the account from Part A, including the
     2-step code.
   - Select the approve button (labelled **Allow** or similar).
   - If the Mac shows a **Keychain** question at that moment, ask the lead before
     answering.
3. **If you can't be at that Mac**, the lead uses a variant that works from any device. The
   lead sends you a short code. You open `https://dash.cloudflare.com/oauth2/device` on your
   phone or computer, log in, enter that code and approve. The code expires after about 5
   minutes. This code is the one exception to "no codes in chat". It is safe for the lead to
   send, because it only completes the lead's own login request. Never send codes back, and
   never approve a code you weren't expecting.

That's all for now.

---

## Part H (later, optional): a token for automatic deploys from GitHub

Do this only when the lead asks. It lets GitHub publish site updates without anyone logging
in. Use an **Account API token**: it belongs to the account, not to a person. (If you signed
up with Google, Apple or GitHub, set a password first. See Part A.)

1. Open **Account API tokens**: <https://dash.cloudflare.com/?to=/:account/api-tokens>.
   You can also go to **Manage account**, then **Account API tokens**. On the newer
   **Settings** layout it's **Manage account**, then **Settings**, then **Account settings**,
   then **Account API tokens**.
2. Select **Create token**. Name it `github-actions-deploy`.
3. Under **Permission policies**, choose **Start from scratch**, **not** a ready-made template
   (the templates grant far more than we need). Set the scope to **Entire Account** (this one
   account only), then grant **only** these two:

   | Permission | Access |
   | --- | --- |
   | **Workers Scripts** | Edit |
   | **Account Settings** | Read |

   That should be enough to publish the site; the first automatic deploy confirms it.
   **Don't** add storage (**Workers R2 Storage**) or database (**D1**) permissions unless the
   lead asks. Those would only be needed if GitHub also uploaded PDFs or loaded search data.
   Without them, a leaked token can't change the storage settings, for example to switch on
   a public bucket address. It could still publish a different site, so treat it like a
   password.

   When a custom domain is added later, the lead will tell you which permission to add for
   that domain. If a deploy fails with a permission error, the lead will name the single
   permission to add.
4. Under **Token expiration**, choose **1 year** and put a reminder in your calendar.
   Leave **Client IP address filtering** empty, because GitHub's machines change addresses.
5. Select **Review token**. Check the **Summary** tab: one policy, this account, the two
   permissions above. Then select **Create token**.
6. The token is shown **once**. It starts with `cfat_`. Don't save it in a note or send it
   anywhere. Go straight to GitHub:
   1. Open the site's GitHub repository, then **Settings**, then **Secrets and variables**,
      then **Actions**.
   2. On the **Secrets** tab, select **New repository secret**.
   3. **Name:** `CLOUDFLARE_API_TOKEN`. **Secret:** paste the token. Select **Add secret**.
   4. Again **New repository secret**. **Name:** `CLOUDFLARE_ACCOUNT_ID`. **Secret:** the
      Account ID. To get it, open **Workers & Pages**, find **Account Details**, and select
      the copy button next to **Account ID**. Select **Add secret**.
7. Tell the lead "token saved in GitHub". Nothing else.

If a token is ever exposed, delete it in the same **Account API tokens** list and create a
new one.

---

## Free-plan limits (verified 18 December 2026)

| What | Free limit | What happens at the limit |
| --- | --- | --- |
| Worker requests | **100,000 a day**, reset at 00:00 UTC (05:30 in India) | Requests that need the Worker (opening PDFs, search) fail with error 1027 until the reset |
| Worker CPU time | **10 ms** per request | That request fails |
| Requests for static site files (pages, covers, scripts) | **Free and unlimited** | — |
| Static files per deploy | 20,000 files, at most 25 MiB each | Deploy is refused |
| Workers per account | 100 | — |
| R2 storage | **10 GB-month** a month (Standard storage only) | Billed above this |
| R2 Class A operations (writes, lists) | **1 million** a month | Billed above this ($4.50 per million) |
| R2 Class B operations (reads) | **10 million** a month | Billed above this ($0.36 per million) |
| R2 data sent to readers | Free | — |
| D1 rows read | **5 million a day**, reset 00:00 UTC | Enforced since 1 Sep 2026: queries fail until reset, and Cloudflare emails you |
| D1 rows written | **100,000 a day**, reset 00:00 UTC | Same as above |
| D1 size per database | **500 MB** | Can't add more data |
| D1 storage, whole account | **5 GB** | Can't add more data |
| D1 databases | 10 | — |
| D1 queries per Worker request | 50 | That request fails |
| D1 point-in-time recovery (Time Travel) | 7 days | — |
| Workers Rate Limiting binding | Cloudflare documents no plan restriction. Not yet confirmed on a Free account | — |

Above the free allowance, R2 storage costs $0.015 per GB-month. For subscriptions started on
or after 1 January 2027 it is $0.0185 (existing subscriptions move to it on 15 March 2027). At
about 200 MB this doesn't affect us.

### Why the bill should stay at $0

- About **200 MB** of PDFs, against a **10 GB** free allowance.
- The bucket is **private**, so every PDF read has to go through our Worker. The free Worker
  stops at 100,000 requests a day, about 3 million a month. Even at two R2 reads per request,
  that stays under the 10 million free.
- Uploads are a few hundred writes, against 1 million free.
- This holds **only while** the bucket stays private, no R2 access keys exist, and nobody
  upgrades the Workers plan. Those three points are in the checklist below.

## Security checklist

- [ ] 2-step login is on for the account owner, with at least two methods, and the backup
      codes are stored offline.
- [ ] The account uses email and password (not only a Google/Apple/GitHub sign-in), with an
      email address the magazine will keep.
- [ ] R2 bucket settings: **Public Development URL** is disabled, and there are no **Custom
      Domains**. Check this once after the lead creates the bucket: **R2**, then the bucket,
      then **Settings**. **Public URL Access** must not say **Allowed**.
- [ ] No R2 **API Tokens** (storage access keys) exist.
- [ ] Budget alert at $1 is set (or you've told the lead it wasn't available).
- [ ] Any API token has only the permissions in Part H (plus any the lead asked for),
      belongs to this account only, has an expiry date, and is stored only in GitHub's
      secrets.
- [ ] The payment method on file is valid and not about to expire.
- [ ] Nobody else is invited as an account member unless needed. If someone is, give them the
      smallest role that does the job.

## Where to watch usage

- **Costs:** **Billing**, then **Billable Usage** (shows daily cost by product and the free
  allowance used).
- **R2:** **R2**, then **Overview**, then the bucket, then the **Metrics** tab:
  <https://dash.cloudflare.com/?to=/:account/r2/overview>.
- **D1:** **D1 SQL database**, then the database, then the **Metrics** tab. Rows read and
  written are under **Row Metrics**: <https://dash.cloudflare.com/?to=/:account/workers/d1>.
- **Workers:** **Workers & Pages**, then the Worker, then **Metrics** (shows requests and
  errors).
- **Email:** Cloudflare emails the account when D1's daily free limit is reached.

## What happens next (the lead's part)

After your "done" and the login approval, the lead will do the following. You don't need to
do any of it.

1. Log in with `npx wrangler login --use-keyring` on the project's Mac. With that option the
   stored login is encrypted, and its key is kept in the Mac's Keychain instead of a
   plain-text file. If you aren't at that Mac, it's
   `npx wrangler login --use-keyring --device`, and the lead sends you the short code (Part G
   step 3). Then the lead confirms the account with `npx wrangler whoami`.
2. Create the private R2 bucket in the Asia-Pacific region, using the name in
   `worker/wrangler.jsonc`: `npx wrangler r2 bucket create ssbmagazine-pdfs --location apac`.
   Then confirm it isn't public with `npx wrangler r2 bucket dev-url get ssbmagazine-pdfs` and
   `npx wrangler r2 bucket domain list ssbmagazine-pdfs`.
3. Create the search database: `npx wrangler d1 create ssbmagazine-search --location apac`,
   and put the printed `database_id` into `worker/wrangler.jsonc`.
4. Upload the **web-optimised** PDF copies (cropped and compressed, never the masters):
   `npx wrangler r2 object put ssbmagazine-pdfs/<path> --file <file> --remote`.
5. Load the search index: a small trial first, then the full load (see the appendix about
   the daily write limit).
6. Deploy the site and the Worker together: `npx wrangler deploy`. A brand-new `workers.dev`
   address can take a minute or two to start answering.
7. Test at `https://ssbmagazine.<your-subdomain>.workers.dev` (with the first part you
   asked for, if you changed it), then tell you the address.
8. Later, if you did Part H, set up automatic deploys from GitHub.

Rough timing for the lead: an afternoon. Uploading about 200 MB of PDFs depends on the
internet connection. The full search load may have to wait for the next UTC day after the
trial.

**Before the public launch:** the final public address. The `workers.dev` address is fine for
testing, but the public launch needs your own domain, added to Cloudflare and attached to the
same Worker. Only then can a free firewall rule (a WAF rate-limiting rule) stop one visitor
from using up the day's 100,000 Worker requests on their own; see the appendix. After that
the `workers.dev` address is switched off.

---

## Appendix for the lead (the editor can skip this)

Things in the docs, or found while checking, that affect the build:

- **D1 rows written: 100,000 a day, per account, and failure locks D1 until 00:00 UTC.** The
  current 47-edition `ssbm_archive.db` has about 19,500 physical rows, including the FTS5
  shadow tables. Scaled to 156 editions, that's roughly 65,000 final rows. The rows written
  during a load can be much higher: FTS5 writes and rewrites `%_data` segments while it
  merges, and `worker/scripts/export_d1.py` also builds a trigram index. **Don't assume a full
  load fits in one day.**
  - **A local dry run can't measure it.** With Wrangler 4.176, `wrangler d1 execute --local
    --file … --json` reports only `duration` per statement, with no row counts. The local
    binding (via `getPlatformProxy`) reported `rows_written: 1` for an FTS5 `'rebuild'` that
    changed 5,086 rows. So `worker/scripts/load-d1.mjs` will print "n/a" locally.
  - **Measure on real D1 instead.** Create a throwaway database (Free allows 10), load a
    subset (say 10 editions), and read rows written from its **Metrics**, then **Row
    Metrics** tab, or from `meta.rows_written` (every remote query returns it). Delete the
    throwaway database, scale up, and plan the full load. The trial uses the same daily
    account budget, so keep it small or run it on a different UTC day.
  - If the full load is too big for one day: load in chunks across UTC days, with each chunk
    safe to re-run. Or reduce FTS merge work. Dashboard and CLI queries count too.
- **100 KB SQL statement limit.** Two `articles.body` values in the current DB are over
  100 KB (the largest is about 313 KB). `worker/scripts/export_d1.py` already keeps statements
  under 90,000 bytes and appends long bodies in chunks. Keep it that way: literal `INSERT`s
  over the limit fail with "Statement too long".
- **FTS5 is supported on D1, including `fts5vocab`, but `d1 export` doesn't work on
  databases with virtual tables.** Keep the build-side SQLite file as the source of truth.
  Time Travel covers only 7 days on Free.
- **Per request on Free:** 50 D1 queries, 50 subrequests, 10 ms CPU. Keep a search to one
  or two prepared statements, or one `batch()`. A batch counts as one query.
- **Maximum query result: 50 MB** (since 4 Nov 2026).
- **Range requests:** static assets answer `Range` with a full `200`. PDFs come from R2
  through the Worker, so the Worker must handle `Range` itself (R2 `get` with `range`) and
  return `206` with `Content-Range`. PDF.js depends on this.
- **When the Free quota runs out**, `run_worker_first` routes get `429`, but plain static
  assets keep being served. Keep the Worker off the asset paths where possible.
- **One client can use up the 100,000 Worker requests a day.** The Worker's rate limits
  (per IPv4 address or IPv6 /64, per minute: PDFs 300, search 30, suggest 60) have no daily
  cap: at the PDF limit one client reaches 100,000 in under six hours, and then PDFs and
  search fail for everyone until 00:00 UTC. On `workers.dev` nothing sits in front of the
  Worker. **Launch prerequisite:** a custom domain plus one WAF rate-limiting rule (the free
  plan has one) on `/api/` and `/pdf/`, counting by IP. Requests the rule blocks never run
  the Worker. Steps: `worker/README.md`, "Deploying", step 11.
- **`workers.dev` always runs Browser Integrity Check.** Default library user agents, such as
  Python's `urllib`, get error 1010. Set a descriptive `User-Agent` in scripted checks. It can
  only be relaxed per path on a custom domain or route.
- **Keep R2 objects in Standard storage.** Infrequent Access has no free allowance.
- **`wrangler login` asks for all scopes by default.** Use `--scopes-list` and `--scopes` to
  narrow them if wanted. Without `--use-keyring`, tokens are stored in plain text in
  `~/.config/.wrangler/config/default.toml`. With it, the file is `default.enc` and the
  key sits in the macOS Keychain. The default flow needs the project Mac's browser to reach
  `localhost:8976`. `--device` avoids that and lets the editor approve from any device.
- **CI token.** Cloudflare's GitHub Actions page suggests the **Edit Cloudflare Workers**
  template. That template has no D1 permission. It does grant account-wide R2 write, KV,
  Tail and Routes on all zones. Part H deliberately uses a narrower custom token: Workers
  Scripts Edit + Account Settings Read. Why that should be enough: in Wrangler 4.176's
  source, deploy skips the D1 lookup when `database_id` is set. It also treats a
  permission-denied R2 bucket lookup as "skip provisioning", not as an error. Confirm on the
  first CI run.
  - A Workers Scripts Edit token can still deploy any code onto the existing R2 and D1
    bindings. It isn't harmless; it only can't change bucket settings.
  - Keep PDF uploads and D1 loads off CI. Run them from the project Mac with the
    `wrangler login` session. Account-wide **Workers R2 Storage: Edit** can "edit bucket
    configuration", which includes the `r2.dev` address.
  - The bucket-scoped alternative (**R2 Buckets** scope, **Workers R2 Storage Bucket Item**)
    is object-level, but Cloudflare documents object-level R2 permissions as working only
    through the S3-compatible API, not the REST API. `wrangler r2 object put` uses the REST
    API (`/accounts/:id/r2/buckets/:bucket/objects/:key` in Wrangler's source), so that token
    won't work with Wrangler.
  - The **Specified Workers** scope (**Individual Workers: Editor**) is narrower still, but
    needs the Worker to exist first. Whether static-asset uploads work with it is
    unverified.
- The Rate Limiting binding (`ratelimits`, period 10 or 60 seconds) is GA. Its limits are
  counted per Cloudflare location and are approximate. Free-plan availability isn't
  documented either way, so confirm it on the first deploy.
- `README.md`, `scripts/pdf/README.md` and `worker/README.md` describe the same design as
  this guide: a private bucket that only the Worker reads (at `/pdf/*`), uploads with
  `wrangler r2 object put` from the project Mac (`scripts/pdf/upload_r2.sh` does every
  edition), no `r2.dev` address and no R2 access keys.

## What could not be verified

These points come from the dashboard, third-party write-ups or Wrangler's source, not from
Cloudflare's documentation:

- The exact screens of the R2 checkout (wording, and whether it shows "$0"). The docs only
  say "complete the checkout flow". The need for a payment method comes from Cloudflare's
  billing docs: "A primary payment method is required to purchase Cloudflare products and
  services".
- Whether an Indian card is charged as an international US-dollar payment, and acceptance by
  specific Indian banks. Cloudflare lists only card networks and wallets. Prices and alert
  thresholds in the docs are in US dollars.
- Whether Cloudflare fills in a `workers.dev` subdomain automatically on the first visit, and
  whether it is based on the email address.
- Whether the old `workers.dev` address redirects after the subdomain is changed. The docs
  only give the address format.
- Whether **Budget alerts** appear on an account whose only usage-billed product is R2. The
  docs only say "Pay-as-you-go accounts only".
- Whether the Workers Rate Limiting binding works on Workers Free.
- The exact wording of the Wrangler login approval page, and whether `--use-keyring` shows a
  macOS Keychain prompt.
- The 2-step login path on the newer **Settings** dashboard layout. The docs describe
  **My Profile**, then **Authentication**.
- That a Workers Scripts Edit + Account Settings Read token is enough for `wrangler deploy`
  with this project's R2 and D1 bindings (from Wrangler 4.176's source, not the docs). Also
  whether a **Specified Workers** token can upload static assets.
- How many rows written D1 bills for FTS5 index building (see the appendix).

## Sources

Fetched from Cloudflare's documentation (Markdown versions of each page) on 18 December
2026. Most pages were last modified between October and December 2026.

- Create account: <https://developers.cloudflare.com/fundamentals/account/create-account/>
- Log in (social login needs a password for API tokens): <https://developers.cloudflare.com/fundamentals/user-profiles/login/>
- Verify email address: <https://developers.cloudflare.com/fundamentals/user-profiles/verify-email-address/>
- Two-factor authentication: <https://developers.cloudflare.com/fundamentals/user-profiles/2fa/>
- New 2FA experience (changelog, 23 Jan 2026): <https://developers.cloudflare.com/changelog/post/2026-01-23-New-2FA-Experience/>
- `workers.dev` (production advice, Browser Integrity Check): <https://developers.cloudflare.com/workers/configuration/routing/workers-dev/>
- Workers limits: <https://developers.cloudflare.com/workers/platform/limits/>
- Workers pricing: <https://developers.cloudflare.com/workers/platform/pricing/>
- Static assets billing and limitations: <https://developers.cloudflare.com/workers/static-assets/billing-and-limitations/>
- Workers spending limits: <https://developers.cloudflare.com/workers/platform/spend-management/>
- Rate Limiting binding: <https://developers.cloudflare.com/workers/runtime-apis/bindings/rate-limit/>
- Rate Limiting GA (changelog): <https://developers.cloudflare.com/changelog/post/2025-09-19-ratelimit-workers-ga/>
- Wrangler configuration (Worker name, automatic provisioning): <https://developers.cloudflare.com/workers/wrangler/configuration/>
- R2 get started: <https://developers.cloudflare.com/r2/get-started/>
- R2 pricing: <https://developers.cloudflare.com/r2/pricing/>
- R2 limits: <https://developers.cloudflare.com/r2/platform/limits/>
- R2 metrics: <https://developers.cloudflare.com/r2/platform/metrics-analytics/>
- R2 public buckets: <https://developers.cloudflare.com/r2/buckets/public-buckets/>
- R2 API tokens: <https://developers.cloudflare.com/r2/api/tokens/>
- R2 data location: <https://developers.cloudflare.com/r2/reference/data-location/>
- D1 limits: <https://developers.cloudflare.com/d1/platform/limits/>
- D1 pricing (row counting, Row Metrics): <https://developers.cloudflare.com/d1/platform/pricing/>
- D1 metrics: <https://developers.cloudflare.com/d1/observability/metrics-analytics/>
- D1 free-tier enforcement (changelog, 1 Sep 2026): <https://developers.cloudflare.com/changelog/post/2026-09-01-d1-free-tier-limit-enforcement/>
- D1 SQL statements (FTS5): <https://developers.cloudflare.com/d1/sql-api/sql-statements/>
- D1 import and export: <https://developers.cloudflare.com/d1/best-practices/import-export-data/>
- Create billing profile (payment methods): <https://developers.cloudflare.com/billing/get-started/create-billing-profile/>
- Billing policy (pre-authorisation, R2 suspension): <https://developers.cloudflare.com/billing/understand/billing-policy/>
- Spending limits and alerts: <https://developers.cloudflare.com/billing/manage/spend-management/>
- Budget alerts: <https://developers.cloudflare.com/billing/manage/budget-alerts/>
- Monitor billable usage: <https://developers.cloudflare.com/billing/manage/billable-usage/>
- Usage-based billing: <https://developers.cloudflare.com/billing/understand/usage-based-billing/>
- Notification types: <https://developers.cloudflare.com/notifications/notification-available/>
- Create API token: <https://developers.cloudflare.com/fundamentals/api/get-started/create-token/>
- Account API tokens (scopes, Review token): <https://developers.cloudflare.com/fundamentals/api/get-started/account-owned-tokens/>
- API token templates: <https://developers.cloudflare.com/fundamentals/api/reference/template/>
- API token permissions: <https://developers.cloudflare.com/fundamentals/api/reference/permissions/>
- Find account ID: <https://developers.cloudflare.com/fundamentals/account/find-account-and-zone-ids/>
- Workers and GitHub Actions: <https://developers.cloudflare.com/workers/ci-cd/external-cicd/github-actions/>
- Wrangler `login` (keyring, device flow, callback port): <https://developers.cloudflare.com/workers/wrangler/commands/general/>
- Wrangler R2 commands: <https://developers.cloudflare.com/workers/wrangler/commands/r2/>
- Wrangler D1 commands: <https://developers.cloudflare.com/workers/wrangler/commands/d1/>
- GitHub repository secrets: <https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets>
