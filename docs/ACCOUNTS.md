# Accounts, plans and limits

Every person belongs to one workspace, normally a company. Projects belong to the workspace, so everybody in it sees them.
The person who made a project, or the owner of the workspace, can delete it.

## What a customer does

1. Creates an account with an email address and a password, and types the code from the email.
2. Gives a name and a company name. This makes a workspace with the free trial.
3. Sees plan, use, people and invitations under **Settings**. An invitation is a link that the owner sends. It works once,
   for one email address, for 7 days.
4. Buys a plan or extra AI use there, and changes the card, the plan or cancels on the payment company's page.
5. Can delete the account there. An owner must first cancel the plan and remove the other people; then the workspace, its
   projects and their files are deleted. What a member made stays in the workspace.

## What the administrator does (Settings, Customers)

- Opens or closes sign-up. It is closed until you open it. Invited people can always create an account.
- Sets the AI money for all free trials together, per month. This is the most that new visitors can cost you.
- Enters the price of the AI model. Without it, OpenRouter prices are read automatically. Other services are counted at a high
  price ($5 read, $25 written per million tokens), so the limit is reached too early rather than too late.
- Changes the limits and price of each plan and of the extra AI use, and enters their Polar product numbers.
- Chooses the plan of a workspace, or pauses it. A paused workspace can still open its designs. A plan chosen here is free.
- Sees the last errors, and downloads the daily backups.

## Payments

[Polar](https://polar.sh) sells the plans, handles cards and tax, and sends invoices. We never see a card number.

1. Make an account at [sandbox.polar.sh](https://sandbox.polar.sh) first. It works like the real one, without real money.
2. Make a monthly product for each plan and a one-time product for the extra AI use, with the same prices as in Settings.
3. Copy each product number into Settings, Customers.
4. Make an access token with the rights `checkouts:write`, `customer_sessions:write`, `subscriptions:read` and `orders:read`.
5. Add a webhook with the address `https://your-address/api/payments/webhook`, the format Raw, and all `subscription` and
   `order` events.
6. Set `POLAR_SERVER` (`sandbox` or `production`), `POLAR_ACCESS_TOKEN` and `POLAR_WEBHOOK_SECRET` on the server.

After a message from Polar, the server asks Polar for the present state, so lost, late or repeated messages do no harm. It also
asks when a customer comes back from paying, and once a day.

| What happens | What the customer gets |
| --- | --- |
| Pays | The plan at once. Use is counted from the day of payment |
| A later payment fails | The plan stays, the AI stops until the card is changed. Polar tries again for some weeks |
| Cancels | The plan until the end of the paid month |
| The plan ends | Designs can be opened and exported (100 CAD steps a month). No new projects |
| Buys extra AI use | It is used after the plan's own AI use and does not expire. It does not work in the trial |
| Gets a refund for it | The same part of it is taken back |

This was checked with a stand-in for Polar on one computer, not yet with a real Polar account.

## How the AI limit works

There are two limits: the AI money of the plan for a month, and the money for one request in the chat (Settings, Customers).

Before each AI call the database reserves the highest cost that this call can have. If the plan has less money left, the answer
is made shorter or the call is not sent. After the call, the real cost replaces the reserved one. Two chats at the same time can
therefore not pass the limit together. When the limit is reached, the last working version is saved and editing by hand continues.

If a call ends without an answer, for example after a timeout, the provider may still charge for it. The reserved cost then stays.
Prices come from you or from the provider's list, so check them against the provider's bill, and set a spending limit at the
provider as well.

The CAD limit counts every build, preview, edit, simulation, drawing and export.
Accounts from before this version, and accounts that the administrator creates, have no limits until you choose a plan for them.
The older chat engine does not count cost, so workspaces with an AI limit cannot use it.

## Before you open sign-up on the hosted version

1. Apply the migrations, then deploy the code.
2. In Supabase, Authentication, keep **Confirm email** on. Without it, people could use an address that is not theirs.
3. Connect your own email service there (custom SMTP). The built-in one is only for testing and does not send to customers.
4. In the email templates **Confirm signup** and **Reset password**, show the code with `{{ .Token }}`.
5. Allow new users to sign up in the Supabase settings, then open sign-up in Shapevio.
6. For Google sign-in: set up the Google provider in Supabase, add `https://your-address/api/auth/callback` to its redirect
   addresses, and set `FORMA_GOOGLE_SIGN_IN=true`. This part has not been tried with a real Google account yet.
7. Read `/terms`, `/privacy` and `/refunds`, and let a lawyer check them. They are drafts. Set `FORMA_LEGAL_NAME`,
   `FORMA_LEGAL_PLACE` and `FORMA_SUPPORT_EMAIL`; until then each page says that it is a draft. On Vercel the
   public pages are shown unless you set `FORMA_PUBLIC_SITE=false`. On your own server they are hidden unless you set it to `true`.
8. Set `CRON_SECRET`, and look in Settings the next day whether a backup was made.

## Try it on your computer

`npm run local` prints each email code in the terminal instead of sending it.
Payments go to a stand-in page, where you can also cancel, let a payment fail, or jump to the next month.
`node scripts/local/smoke.mjs --part=accounts` checks sign-up, invitations, plans and limits.
`node scripts/local/smoke.mjs --part=customers` checks paying, leaving, the backup, and five customers at the same moment.
