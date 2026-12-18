# FirstBank FirstChekOut payments

New membership activation, renewal and donation checkouts use FirstBank's FirstChekOut hosted payment page. YMCA does not collect or store card credentials. All payment amounts and membership fee calculations remain server-controlled. Paystack is retained for verification/reconciliation of old transactions (or an explicit temporary rollback).

## Merchant credentials

Create a sandbox merchant account at [FirstChekOut Sandbox](https://www.firstchekoutdev.com/sandbox). In Settings → API Keys and Webhooks, obtain the merchant ID, public key, secret key, client ID and client secret. Keep secrets in your backend environment variables, not GitHub or Vite variables.

Use the root `.env` for local development, and backend host environment settings for hosted deployments:

```dotenv
PAYMENT_GATEWAY=firstchekout
FIRSTCHEKOUT_ENABLED=false
FIRSTCHEKOUT_ENVIRONMENT=sandbox
FIRSTCHEKOUT_MERCHANT_ID=
FIRSTCHEKOUT_PUBLIC_KEY=
FIRSTCHEKOUT_SECRET_KEY=
FIRSTCHEKOUT_CLIENT_ID=
FIRSTCHEKOUT_CLIENT_SECRET=
```

The checkout is disabled by default. To test in a **separate local/test database**, set `DJANGO_DEBUG=true`, supply sandbox credentials and set `FIRSTCHEKOUT_ENABLED=true`. Sandbox transactions are blocked when Django DEBUG is false. Never use sandbox credentials or test transactions on your real membership database.

Set the FirstChekOut merchant dashboard webhook URL to `https://<api-host>/api/v1/payment/firstchekout/webhook` (no trailing slash). The webhook validates the raw body using the merchant secret's HMAC-SHA512 signature; an authenticated server-side requery is required for fulfillment.

Run `python manage.py migrate` in `ymca_api` after deploying the new backend. The new migration adds a FirstChekOut choice and does not alter historical transaction records.

## Payment flow

1. YMCA creates a pending transaction and sends its own reference and naira amount to the bank's hosted link API using an OAuth access token.
2. The YMCA verification page keeps the reference and opens the bank's checkout in a separate tab. The customer returns to that page to verify payment. A signed webhook can also trigger verification.
3. The server checks the exact FirstChekOut and YMCA references, merchant, currency (NGN), amount and successful payment status. A database lock prevents duplicate fulfillment. Status notifications never activate membership by themselves.
4. Donations remain independent of membership cards. The local transaction record retains the payment type, donor/member label, membership number and years paid. FirstChekOut receives the payment purpose; the bank controls the appearance of the hosted page and receipts.

Sandbox and live use separate API hosts and credentials. Previous Paystack transactions are verified by their original provider; the legacy webhook at `/api/v1/payment/webhook` remains available if a Paystack secret is configured. To temporarily use Paystack for new payments, explicitly set `PAYMENT_GATEWAY=paystack` and configure Paystack credentials.

## Before going live

- Run `npm run test:payments` and `npm run test:security`.
- Run Django tests: `DJANGO_DEBUG=true python manage.py test transaction` in `ymca_api`.
- Test successful/failed/pending donations, membership activation and arrears-based renewal against the actual sandbox API, including signed webhooks and duplicate delivery. Do not use sample credentials from public docs.
- Confirm the exact hosted checkout hostname and the query response's `currency` field. The bank's API reference says currency is returned but its example omits it; the backend deliberately rejects missing currency and must not be weakened without an authoritative contract.
- Confirm actual webhook delivery and customer return behavior. Hosted link creation has no documented callback URL field, so the verification page stays available in a separate tab.
- Complete FirstBank's merchant onboarding and approval. After sandbox acceptance, set `FIRSTCHEKOUT_ENVIRONMENT=live`, `DJANGO_DEBUG=false`, live keys and `FIRSTCHEKOUT_ENABLED=true`, using your production database and HTTPS host. Perform a controlled live smoke test and reconcile the transaction before public rollout.

Official references: [authentication](https://www.firstchekoutdev.com/onlinedoc/api/authentication), [hosted link and query API](https://www.firstchekoutdev.com/onlinedoc/api/transactions), [webhooks](https://www.firstchekoutdev.com/onlinedoc/webhooks), [credentials](https://www.firstchekoutdev.com/onlinedoc/keys).
