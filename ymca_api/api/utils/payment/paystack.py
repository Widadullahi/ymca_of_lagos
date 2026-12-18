import requests
from decimal import Decimal, InvalidOperation
from django.core.exceptions import ValidationError
from django.db import transaction as db_transaction
from django.conf import settings
from api.utils.response.response_format import bad_request_response, success_response
from transaction.models import Transaction

from .workflow import PaymentWorkflow

class Paystack(PaymentWorkflow):
    """Legacy Paystack gateway; retained for previously created transactions."""
    gateway = 'paystack'

    @staticmethod
    def get_header():
        if not settings.PAYSTACK_SECRET_KEY:
            raise ValueError("Paystack secret key is not configured")
        headers = {
            "Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}",
            "Content-Type": "application/json"
        }
        return headers

    @staticmethod
    def initialize(transaction, email, redirect_url):
        metadata = Paystack.save_metadata(transaction, email)
        try:
            response = requests.post(
                'https://api.paystack.co/transaction/initialize',
                json={
                    'email': email,
                    'amount': int(transaction.amount * 100),
                    'currency': 'NGN',
                    'reference': str(transaction.id),
                    'callback_url': redirect_url,
                    'metadata': metadata,
                },
                headers=Paystack.get_header(), timeout=20,
            )
            result = response.json()
            if response.ok and result.get('status') is True:
                return success_response(data={
                    'payment_url': result['data']['authorization_url'],
                    'payment_reference': str(transaction.id),
                })
            message = result.get('message', 'Failed to initiate payment.')
        except (requests.RequestException, ValueError, KeyError):
            message = 'Unable to initialize Paystack checkout. Please try again.'
        transaction.status = 'failed'
        transaction.response = {**(transaction.response or {}), 'error': message}
        transaction.save(update_fields=['status', 'response', 'updated_at'])
        return bad_request_response(message=message)
    
    @staticmethod
    def validate_payment(reference):
        try:
            transaction = Transaction.objects.get(id=reference, payment_gateway='paystack')
        except (Transaction.DoesNotExist, ValueError, ValidationError):
            return bad_request_response(message='Transaction not found.')
        try:
            response = requests.get(
                f'https://api.paystack.co/transaction/verify/{transaction.id}',
                headers=Paystack.get_header(), timeout=20,
            )
            result = response.json()
            if not response.ok or result.get('status') is not True:
                return bad_request_response(message='Payment verification failed.')
            data = result['data']
            if (data.get('reference') != str(transaction.id) or data.get('currency') != 'NGN'
                    or Decimal(str(data.get('amount'))) != transaction.amount * 100):
                return bad_request_response(message='Payment details do not match the transaction.')
            with db_transaction.atomic():
                transaction = Transaction.objects.select_for_update().get(pk=transaction.pk)
                if transaction.status != 'success':
                    if data.get('status') == 'success':
                        Paystack.apply_payment_success(transaction, data)
                    elif data.get('status') == 'failed':
                        transaction.status = 'failed'
                        transaction.response = {**(transaction.response or {}), 'paystack': data}
                        transaction.save(update_fields=['status', 'response', 'updated_at'])
                        return bad_request_response(message='Payment not successful.')
                    else:
                        return bad_request_response(message='Payment still processing')
            return success_response(message='Payment successful.', data={
                'transaction_id': str(transaction.id), 'success': True, 'amount': transaction.amount,
            })
        except (requests.RequestException, ValueError, KeyError, InvalidOperation):
            return bad_request_response(message='Unable to verify payment at the moment')
        
    @staticmethod
    def process_webhook(payload):
        if payload.get('event') != 'charge.success':
            return success_response(message='Event acknowledged.')
        reference = (payload.get('data') or {}).get('reference')
        if not reference:
            return bad_request_response(message='Payment reference is required')
        return Paystack.validate_payment(reference)
