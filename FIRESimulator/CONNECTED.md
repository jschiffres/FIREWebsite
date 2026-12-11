# Connected accounts: pilot and member rollout

Connected is opt-in. The allowlisted pilot can run without billing; paid member access requires explicit configuration. Opening a plan does not poll Plaid.

## Run locally (Sandbox)

From `FIRESimulator`, with the app's virtual environment active:

```powershell
python -m pip install -r ..\requirements.txt
python manage.py migrate
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Generate the encryption key **once**, in a private terminal. Save it in your password manager and reuse it across restarts. It is not your Plaid secret. Losing the key prevents use of the stored tokens; do not generate a new one for an existing database. Keep credentials, keys and database copies out of Git and chat.

```powershell
python manage.py connected_sandbox YOUR_LOCAL_USERNAME
```

Enter the client ID, **Sandbox** secret and saved encryption key when prompted (or supply `PLAID_CLIENT_ID`, `PLAID_SANDBOX_SECRET` and `PLAID_TOKEN_KEY` via the process environment). Use an existing active local Django username. The launcher binds to `127.0.0.1`, requires local SQLite, and never enables Production. Unlike the original smoke test, these connections persist across restarts. Use **Disconnect** when finished.

## Exercise both balance modes

1. Sign in as the pilot user. Open **My account → Manage connected accounts**, connect a Sandbox investment institution through Plaid Link, and choose test accounts. Compare the balance and last-check time with the plan form. For a household, each partner authorizes their own login in a separate Link session. Give each connection a label and select joint accounts only once. When adding another login at the same institution, Michifi compares account identifiers from Plaid, using masked account numbers when persistent IDs are unavailable. A possible overlap or insufficient identifiers blocks the new selection without changing the existing connection. Each login can be disconnected separately.
2. In a disposable plan, edit an existing account and choose **Copy once**. Cancel first: the saved amount must not change. Repeat and save: the amount should be copied, with the original account type, tax treatment, and assumptions.
3. Switch the test plan account to **Keep in sync** (or use a second test plan if your plan limit allows). Choose **Refresh all balances** from Connected accounts. Linking takes an initial snapshot without using the weekly refresh. Starting a batch reserves the user's next seven days, even if a provider fails or the user disconnects an institution. The page shows when the next refresh is available. Successful institutions update independently; failed institutions retain their previous snapshots. Only synced plan amounts track the latest balance. Reload an already open plan dashboard to see its updated projection. Sandbox balances can be unchanged between requests; the automated tests exercise changing balances.
4. Open a shared read-only link or sign in as another user: neither should expose the owner's connected account names or institution metadata. A shared plan still displays saved plan amounts, including subsequent synced updates. Disconnect as the pilot user; plans should retain their last amounts without receiving further updates.

## Before a live test

### Render staging setup

1. Deploy the pilot commit on a **staging-only branch** to a new Render web service. Do not change the branch, environment group, or database of the existing michifi.com service. Restrict staging ingress to the tester (for example via an IP restriction or access proxy). The app's pilot allowlist protects the Connected routes, not the whole site. Use a disposable, unshared plan.
2. With the Render root directory at the repository root, use build command `pip install -r requirements.txt && python FIRESimulator/manage.py collectstatic --noinput`, pre-deploy command `python FIRESimulator/manage.py migrate --noinput && python FIRESimulator/manage.py createcachetable`, and start command `gunicorn --chdir FIRESimulator FIRESimulator.wsgi:application --bind 0.0.0.0:$PORT`. On a single-instance service without pre-deploy or Shell access, use this Start Command instead: `python FIRESimulator/manage.py migrate --noinput && python FIRESimulator/manage.py createcachetable && exec gunicorn --chdir FIRESimulator FIRESimulator.wsgi:application --bind 0.0.0.0:$PORT`. Do not run `connected_sandbox` on the host.
3. Use a dedicated staging Postgres `DATABASE_URL`, a new strong `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=False`, and no Stripe secrets. Set `DJANGO_ALLOWED_HOSTS` to the staging hostname (no scheme); set `SITE_URL` and `DJANGO_CSRF_TRUSTED_ORIGINS` to its exact HTTPS origin. Confirm that signing in and posting a form both work there.
4. Create your staging account. In the staging shell run `python FIRESimulator/manage.py shell`, then `from django.contrib.auth import get_user_model` and `print(get_user_model().objects.values_list('pk', 'username').get(username='YOUR_STAGING_USERNAME'))`. Set the two pilot variables below using this result, **not your local database ID**.
5. First verify Link and its OAuth return on this hostname with Sandbox credentials and a synthetic account. Disconnect the synthetic institution **before** switching environments. Only then enable Production for the single-account acceptance test below. Keep the staging encryption key stable and store it separately from the database.

Use a private HTTPS staging deployment and a **separate database, encryption key, and Plaid Production credentials**. Provision the intended user before enabling the pilot. Set both `CONNECTED_PILOT_USERNAME` and `CONNECTED_PILOT_USER_ID` to that user's staging username and numeric database ID. Set `PLAID_ENV=production`, `PLAID_CLIENT_ID`, `PLAID_PRODUCTION_SECRET`, `PLAID_TOKEN_KEY`, and `PLAID_REDIRECT_URI` via the deployment's secret settings. Register the exact return URL for the Connected accounts page (`https://YOUR-STAGING-HOST/lab/connected/`) in Plaid. Set `DJANGO_DEBUG=False`, configure HTTPS and secure cookies, verify access controls and OAuth return in Sandbox, and confirm product coverage, fees and consent text before connecting a real account.

Initially connect only your own account, compare **current balance** (not available cash) with your institution, exercise copy, sync, refresh and disconnect, and check Plaid usage. Do not copy production tokens or a production database into the local Sandbox. Before changing the allowlist or removing the encryption key, disconnect outstanding institutions.

## Production membership rollout

Connected members can create an alternate from **Life Plan → Scenario Planning**. A copy starts with its own items and projections; explicitly synced accounts keep their existing owner-scoped balance links. A balance refresh can therefore update the same account in both workspaces. Manual balances and copied snapshots stay independent. Creating a scenario never opens a new Plaid connection.

1. Back up the production database, deploy with `CONNECTED_MEMBERS_ENABLED=false` and run `python FIRESimulator/manage.py migrate` before serving the new code. Existing Free and Premium memberships are preserved; no existing member automatically receives Connected.
2. Verify the four recurring USD prices in **live** Stripe against the site: Premium $2.99/month or $17.99/year; Connected $5.99/month or $35.99/year. Set `STRIPE_MONTHLY_PRICE_ID`, `STRIPE_YEARLY_PRICE_ID`, `STRIPE_CONNECTED_MONTHLY_PRICE_ID`, and `STRIPE_CONNECTED_YEARLY_PRICE_ID` to their matching live `price_…` IDs. The displayed prices do not change Stripe charges. Before replacing IDs, check existing subscriptions: keep existing recognized Premium product IDs for grandfathered prices on those products, or coordinate a subscription migration. Do not replace Connected IDs while subscribers still use them without a migration. Do not reuse prices across tiers.
3. Configure the Stripe customer portal to allow switches between the offered Premium and Connected products/prices, select the intended proration and cancellation policies, and enable invoice and payment-method management. Keep `STRIPE_SECRET_KEY` and the signing secret `STRIPE_WEBHOOK_SECRET` for this environment in the deployment secret store. Register `https://YOUR-HOST/stripe/webhook/` for `checkout.session.completed`, `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted` and `invoice.payment_failed`. The endpoint needs read access to current subscriptions; returning from checkout alone never grants access.
4. Configure the production HTTPS site and CSRF origins, approved Plaid Production access, `PLAID_ENV=production`, `PLAID_CLIENT_ID`, `PLAID_PRODUCTION_SECRET`, a stable `PLAID_TOKEN_KEY`, and the exact registered `PLAID_REDIRECT_URI=https://YOUR-HOST/lab/connected/`. Keep `DJANGO_DEBUG=False`, `PREMIUM_DEMO_UPGRADE=false` and `LAB_ENABLED=true`. Clear the pilot username and ID on public production unless a deliberate unpaid exception is required.
5. Before enabling purchases in production, rehearse with **Stripe test mode, Plaid Sandbox, and a separate staging database**: verified Free to both paid tiers, Premium to Connected, Connected to Premium, payment failure and cancellation, replay of an old event, and owner-only disconnect after downgrade. Check email transitions, billing portal proration, webhook delivery, and that saved plan amounts survive revocation. Only after approval set `CONNECTED_MEMBERS_ENABLED=true` with live credentials and prices on production.

Only active/trialing subscriptions with a configured Connected price unlock bank connections. Matching Premium prices or legacy configured Premium products grant Premium features only. A scheduled cancellation retains benefits until the paid subscription actually ends. Past-due or canceled subscriptions do not grant paid access. To pause member connections and new Connected checkout, set `CONNECTED_MEMBERS_ENABLED=false`; separately disable switches into Connected in Stripe's portal. Leave the webhook, encryption key and Plaid configuration available: existing owners can revoke institutions from **My account** without buying another subscription. Pausing the feature does not cancel Stripe billing or revoke Plaid items automatically.
