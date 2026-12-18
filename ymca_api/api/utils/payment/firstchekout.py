"""FirstBank FirstChekOut hosted payments (no card data handled by YMCA)."""
import re
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit
from uuid import UUID

import requests
from django.conf import settings
from django.db import transaction as db_transaction

from api.utils.response.response_format import bad_request_response, success_response
from transaction.models import Transaction
from .workflow import PaymentWorkflow


class FirstChekout(PaymentWorkflow):
    gateway = 'firstchekout'
    minimum_amount = Decimal('1.00')
    HOSTS = {
        'sandbox': 'www.firstchekoutdev.com',
        'live': 'www.firstchekout.com',
    }
    CHECKOUT_HOSTS = {'paymentcheckoutui.azurewebsites.net', 'www.firstchekout.com',
                      'firstchekout.com', 'www.firstchekoutdev.com', 'firstchekoutdev.com'}
    CURRENCY = 'NGN'
    TIMEOUT = (5, 20)

    @classmethod
    def configuration_error(cls):
        if not settings.FIRSTCHEKOUT_ENABLED:
            return 'Online payments are not configured yet. Please try again later.'
        environment = settings.FIRSTCHEKOUT_ENVIRONMENT
        if environment not in cls.HOSTS:
            return 'Payment environment is not configured.'
        # Never let sandbox transactions activate production memberships.
        if (environment == 'sandbox') != settings.DEBUG:
            return 'The payment environment does not match the application environment.'
        required = (settings.FIRSTCHEKOUT_MERCHANT_ID, settings.FIRSTCHEKOUT_PUBLIC_KEY,
                    settings.FIRSTCHEKOUT_SECRET_KEY, settings.FIRSTCHEKOUT_CLIENT_ID,
                    settings.FIRSTCHEKOUT_CLIENT_SECRET)
        if not all(required):
            return 'Online payments are not configured yet. Please try again later.'
        if environment == 'sandbox' and not all(key.startswith('sb-') for key in required[1:3]):
            return 'Sandbox merchant keys are required.'
        if environment == 'live' and any(key.startswith('sb-') for key in required[1:3]):
            return 'Live merchant keys are required.'
        return None

    @classmethod
    def base_url(cls):
        return 'https://' + cls.HOSTS[settings.FIRSTCHEKOUT_ENVIRONMENT]

    @staticmethod
    def response_object(response):
        if not 200 <= response.status_code < 300:
            raise ValueError('FirstChekOut request failed')
        payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError('Unexpected gateway response')
        return payload

    @classmethod
    def authorization(cls):
        # Obtain a fresh short-lived token per payment request. Never log credentials.
        response = requests.post(
            cls.base_url() + '/identityserver/api/v2/Authenticate/token',
            data={'client_Id': settings.FIRSTCHEKOUT_CLIENT_ID,
                  'client_Secret': settings.FIRSTCHEKOUT_CLIENT_SECRET,
                  'grant_type': 'client_credentials'},
            headers={'Accept': 'application/json'},
            timeout=cls.TIMEOUT, allow_redirects=False,
        )
        result = cls.response_object(response)
        if result.get('isSuccess') is not True or not isinstance(result.get('value'), dict):
            raise ValueError('Authentication failed')
        token = result['value'].get('access_token')
        if not isinstance(token, str) or not token.strip() or any(c.isspace() for c in token):
            raise ValueError('Missing token')
        return {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}

    @staticmethod
    def data_object(result):
        if result.get('status') != 'OK' or not isinstance(result.get('data'), dict):
            raise ValueError('FirstChekOut request failed')
        return result['data']

    @classmethod
    def trusted_checkout(cls, value):
        if not isinstance(value, str) or not value or any(c.isspace() for c in value):
            return False
        parsed = urlsplit(value)
        return (parsed.scheme == 'https' and parsed.hostname in cls.CHECKOUT_HOSTS
                and parsed.username is None and parsed.password is None
                and parsed.port in (None, 443) and not parsed.fragment)

    @staticmethod
    def valid_gateway_reference(reference):
        return isinstance(reference, str) and re.fullmatch(r'TX-[A-Za-z0-9]{1,96}', reference) is not None

    @classmethod
    def initialize(cls, transaction, email, redirect_url):
        # The bank's hosted-link endpoint does not document a per-request return URL.
        # The client keeps the YMCA verification page open instead.
        metadata = cls.save_metadata(transaction, email)
        environment = settings.FIRSTCHEKOUT_ENVIRONMENT
        metadata.update(firstchekout_environment=environment, currency=cls.CURRENCY,
                        is_test=environment == 'sandbox')
        transaction.response = metadata
        transaction.save(update_fields=['response', 'updated_at'])
        payer_name = (metadata.get('name') if transaction.transaction_type == 'DONATION'
                      else f'{transaction.user.first_name or ""} {transaction.user.last_name or ""}'.strip())
        try:
            response = requests.post(
                cls.base_url() + '/apigateway/api/v1/transactions/paymentLink',
                json={
                    # The hosted endpoint expects MAJOR units (naira), unlike Paystack.
                    'Amount': float(transaction.amount), 'currency': cls.CURRENCY,
                    'PayerEmail': email, 'PayerName': payer_name or email,
                    'Purpose': metadata['description'],
                    'PublicKey': settings.FIRSTCHEKOUT_PUBLIC_KEY,
                    'paymentReference': str(transaction.id),
                },
                headers=cls.authorization(), timeout=cls.TIMEOUT, allow_redirects=False,
            )
            data = cls.data_object(cls.response_object(response))
            provider_reference = data.get('transactionReference')
            payment_url = data.get('paymentUrl')
            if not cls.valid_gateway_reference(provider_reference) or not cls.trusted_checkout(payment_url):
                raise ValueError('Invalid hosted checkout response')
            transaction.response = {**metadata, 'firstchekout_reference': provider_reference}
            transaction.save(update_fields=['response', 'updated_at'])
            return success_response(data={'payment_url': payment_url, 'payment_reference': str(transaction.id),
                                          'payment_gateway': cls.gateway})
        except (requests.RequestException, ValueError, TypeError, KeyError):
            message = 'Unable to open FirstChekOut checkout. Please try again later.'
            transaction.status = 'failed'
            transaction.response = {**metadata, 'error': message}
            transaction.save(update_fields=['status', 'response', 'updated_at'])
            return bad_request_response(message=message, status_code=502)

    @classmethod
    def query(cls, provider_reference):
        if not cls.valid_gateway_reference(provider_reference):
            raise ValueError('Invalid provider reference')
        response = requests.get(
            cls.base_url() + '/apigateway/api/v1/transactions/referenceId/' + provider_reference,
            headers={**cls.authorization(), 'Merchant-Id': settings.FIRSTCHEKOUT_MERCHANT_ID,
                     'Secret-Key': settings.FIRSTCHEKOUT_SECRET_KEY},
            timeout=cls.TIMEOUT, allow_redirects=False,
        )
        return cls.data_object(cls.response_object(response))

    @classmethod
    def validate_payment(cls, reference, *, webhook_reference=None):
        try:
            local_id = UUID(str(reference))
            transaction = Transaction.objects.get(id=local_id, payment_gateway=cls.gateway)
        except (ValueError, TypeError, Transaction.DoesNotExist):
            return bad_request_response(message='Transaction not found.')
        error = cls.configuration_error()
        if error:
            return bad_request_response(message=error, status_code=503)
        metadata = transaction.response or {}
        provider_reference = metadata.get('firstchekout_reference')
        if webhook_reference is not None and webhook_reference != provider_reference:
            return bad_request_response(message='Payment reference does not match.')
        if (metadata.get('firstchekout_environment') != settings.FIRSTCHEKOUT_ENVIRONMENT
                or metadata.get('currency') != cls.CURRENCY or not cls.valid_gateway_reference(provider_reference)):
            return bad_request_response(message='Payment is not available in this environment.')
        try:
            data = cls.query(provider_reference)
            # Authenticate and compare merchant, both references, amount and currency.
            # A missing currency is not accepted: confirm this field in sandbox before production.
            amount = Decimal(str(data.get('amount')))
            if (str(data.get('merchantId')) != settings.FIRSTCHEKOUT_MERCHANT_ID
                    or data.get('transactionReference') != provider_reference
                    or data.get('paymentReference') != str(transaction.id)
                    or data.get('currency') != cls.CURRENCY
                    or not amount.is_finite() or amount != transaction.amount):
                return bad_request_response(message='Payment details do not match the transaction.')
            # Keep only necessary status/transaction data, not the entire provider response.
            verified = {key: data[key] for key in ('merchantId', 'transactionReference',
                        'paymentReference', 'amount', 'currency', 'status')}
        except (requests.RequestException, ValueError, TypeError, KeyError, InvalidOperation):
            return bad_request_response(message='Unable to verify payment at the moment', status_code=503)
        with db_transaction.atomic():
            transaction = Transaction.objects.select_for_update().get(pk=transaction.pk)
            # Do not fulfill twice, even on concurrent webhook and customer verification.
            if transaction.status != 'success':
                if data.get('status') == 'SUCCESS':
                    cls.apply_payment_success(transaction, verified)
                elif data.get('status') == 'FAILED':
                    transaction.status = 'failed'
                    transaction.response = {**(transaction.response or {}), cls.gateway: verified}
                    transaction.save(update_fields=['status', 'response', 'updated_at'])
                    return bad_request_response(message='Payment not successful.')
                else:
                    return bad_request_response(message='Payment still processing')
        return success_response(message='Payment successful.', data={
            'transaction_id': str(transaction.id), 'success': True, 'amount': transaction.amount,
        })
