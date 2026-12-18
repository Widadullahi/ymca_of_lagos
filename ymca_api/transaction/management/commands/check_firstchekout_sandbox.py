"""Read-only diagnostic for FirstChekOut sandbox configuration."""
from decimal import Decimal, InvalidOperation

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from api.utils.payment.firstchekout import FirstChekout


class Command(BaseCommand):
    help = ("Verify sandbox OAuth credentials, optionally requery a sandbox "
            "transaction. Does not create payments or change member records.")

    def add_arguments(self, parser):
        parser.add_argument(
            '--transaction-reference',
            help='Existing FirstChekOut TX-… sandbox reference to requery (optional).',
        )

    def handle(self, *args, **options):
        if settings.FIRSTCHEKOUT_ENVIRONMENT != 'sandbox' or not settings.DEBUG:
            raise CommandError('This command is restricted to a DEBUG sandbox environment.')
        error = FirstChekout.configuration_error()
        if error:
            raise CommandError(error)

        reference = options.get('transaction_reference')
        if reference and not FirstChekout.valid_gateway_reference(reference):
            raise CommandError('Invalid FirstChekOut transaction reference.')

        try:
            FirstChekout.authorization()
        except (requests.RequestException, ValueError, TypeError, KeyError):
            # Never print the upstream response, request headers, token, or credentials.
            raise CommandError(
                'Sandbox OAuth failed. Check connectivity, Client ID and Client Secret.'
            ) from None

        self.stdout.write(self.style.SUCCESS('FirstChekOut sandbox authentication succeeded.'))
        if not reference:
            self.stdout.write('No payment created and no membership or donation records changed.')
            return

        try:
            result = FirstChekout.query(reference)
        except (requests.RequestException, ValueError, TypeError, KeyError):
            raise CommandError(
                'Sandbox requery failed. Check the merchant keys and transaction reference.'
            ) from None

        merchant_matches = str(result.get('merchantId')) == settings.FIRSTCHEKOUT_MERCHANT_ID
        reference_matches = result.get('transactionReference') == reference
        currency = result.get('currency')
        status = result.get('status')
        self.stdout.write(f'Merchant matches: {merchant_matches}')
        self.stdout.write(f'FirstChekOut reference matches: {reference_matches}')
        self.stdout.write('Currency: ' + (currency if currency in ('NGN', 'USD') else 'missing or unexpected'))
        self.stdout.write('Status: ' + (status if status in (
            'SUCCESS', 'PENDING', 'FAILED', 'NOT_COMPLETED', 'INITIATED'
        ) else 'missing or unexpected'))
        try:
            amount = Decimal(str(result.get('amount')))
            if not amount.is_finite() or amount < 0 or amount > Decimal('99999999.99'):
                raise InvalidOperation
            self.stdout.write(f'Amount (gateway major units): {amount:.2f}')
        except (InvalidOperation, ValueError):
            self.stdout.write('Amount: missing or unexpected')

        if not merchant_matches or not reference_matches or currency != 'NGN':
            raise CommandError('The response does not meet YMCA verification requirements.')
        self.stdout.write(self.style.SUCCESS('Sandbox requery returned matching merchant, reference and NGN currency.'))
        self.stdout.write('No membership or donation records changed.')
