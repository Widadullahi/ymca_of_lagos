"""Gateway-independent transaction and membership business rules."""
import datetime
from decimal import Decimal

from account.models import IDCard, User
from transaction.models import Transaction
from api.utils.response.response_format import bad_request_response


class PaymentWorkflow:
    gateway = None
    minimum_amount = Decimal('0.01')

    @staticmethod
    def configuration_error():
        return None

    @staticmethod
    def next_may_31(reference_date: datetime.date | None = None) -> datetime.date:
        """Return May 31st of the year following the given reference date.

        If no reference date is provided, uses today's date.
        This enforces the policy: ID cards expire May 31st of the following year
        after the payment date.
        """
        if reference_date is None:
            reference_date = datetime.date.today()
        return datetime.date(reference_date.year + 1, 5, 31)

    @staticmethod
    def expiry_after_payment(years: int = 1, reference_date: datetime.date | None = None) -> datetime.date:
        """Return the May 31st expiry after paying for the given number of years."""
        if reference_date is None:
            reference_date = datetime.date.today()

        safe_years = max(1, int(years or 1))
        return datetime.date(reference_date.year + safe_years, 5, 31)

    @staticmethod
    def get_member_prefix(user: User) -> str:
        try:
            id_number = (user.idcard.id_number or '').upper()
        except Exception:
            id_number = ''

        if id_number.startswith('LYY'):
            return 'LYY'
        if id_number.startswith('LYA'):
            return 'LYA'
        return ''

    @staticmethod
    def is_honorary_or_life(user: User) -> bool:
        membership_type = (getattr(user, 'membership_type', '') or '').lower()
        return membership_type in ['honorary', 'life']

    @staticmethod
    def get_membership_amount(user: User, renew: bool) -> int:
        if PaymentWorkflow.is_honorary_or_life(user):
            return 0

        member_prefix = PaymentWorkflow.get_member_prefix(user)
        if member_prefix == 'LYY':
            return 2000 if renew else 2500
        if member_prefix == 'LYA':
            return 2500 if renew else 3000
        return 2500 if renew else 3000

    @staticmethod
    def calculate_activation_amount(user: User, years: int) -> int:
        safe_years = max(1, int(years or 1))
        if PaymentWorkflow.is_honorary_or_life(user):
            return 0
        first_payment = PaymentWorkflow.get_membership_amount(user, renew=False)
        renewal_payment = PaymentWorkflow.get_membership_amount(user, renew=True)
        return first_payment + (max(0, safe_years - 1) * renewal_payment)

    @staticmethod
    def calculate_renewal_amount(user: User, years: int) -> int:
        safe_years = max(1, int(years or 1))
        if PaymentWorkflow.is_honorary_or_life(user):
            return 0
        return PaymentWorkflow.get_membership_amount(user, renew=True) * safe_years

    @staticmethod
    def calculate_arrears_years(user: User, reference_date: datetime.date | None = None) -> int:
        if reference_date is None:
            reference_date = datetime.date.today()

        try:
            card = user.idcard
        except Exception:
            card = None

        expiry_date = getattr(card, 'expired_at', None) or getattr(user, 'membership_expiry', None)
        if not expiry_date or expiry_date >= reference_date:
            return 1

        return max(1, reference_date.year - expiry_date.year)

    @staticmethod
    def save_metadata(transaction, email):
        labels = {
            'DONATION': 'Donation',
            'ID': 'Membership Activation',
            'RENEWAL': 'Membership Renewal',
        }
        label = labels[transaction.transaction_type]
        metadata = {
            **(transaction.response or {}),
            'transaction_type': transaction.transaction_type,
            'payment_type': label,
            'description': f'YMCA Lagos - {label}',
            'payment_reference': str(transaction.id),
        }
        fields = [
            {'display_name': 'Payment Type', 'variable_name': 'payment_type', 'value': label},
            {'display_name': 'YMCA Reference', 'variable_name': 'payment_reference', 'value': str(transaction.id)},
        ]
        if transaction.transaction_type == 'DONATION':
            fields.append({'display_name': 'Donor Name', 'variable_name': 'donor_name', 'value': metadata['name']})
        elif transaction.user:
            name = f'{transaction.user.first_name or ""} {transaction.user.last_name or ""}'.strip()
            fields.append({'display_name': 'Member Name', 'variable_name': 'member_name', 'value': name or email})
            try:
                card_number = transaction.user.idcard.id_number
            except IDCard.DoesNotExist:
                card_number = ''
            if card_number:
                fields.append({'display_name': 'Membership Number', 'variable_name': 'membership_number', 'value': card_number})
            fields.append({'display_name': 'Years Paid', 'variable_name': 'charged_years', 'value': metadata['charged_years']})
        metadata['custom_fields'] = fields
        transaction.response = metadata
        transaction.save(update_fields=['response', 'updated_at'])
        return metadata

    @classmethod
    def charge_user(cls, request, user_id, transaction_type, **kwargs):
        error = cls.configuration_error()
        if error:
            return bad_request_response(message=error, status_code=503)
        user = request.user
        try:
            requested_years = max(1, int(request.data.get('years') or 1))
        except (TypeError, ValueError):
            return bad_request_response(message='Invalid number of years')
        arrears_years = cls.calculate_arrears_years(user) if transaction_type == 'RENEWAL' else 0
        charged_years = max(requested_years, arrears_years)
        amount = (cls.calculate_renewal_amount(user, charged_years) if transaction_type == 'RENEWAL'
                  else cls.calculate_activation_amount(user, charged_years))
        if amount <= 0:
            return bad_request_response(message='Amount must be greater than zero')
        transaction = Transaction.objects.create(
            user=user, amount=amount, transaction_type=transaction_type, payment_gateway=cls.gateway,
            response={'requested_years': requested_years, 'charged_years': charged_years,
                      'arrears_years': arrears_years, 'transaction_type': transaction_type, 'enforced_amount': amount},
        )
        return cls.initialize(transaction, user.email, request.data.get('redirect_url'))

    @classmethod
    def charge_user_for_donation(cls, request, amount, name, email=None, phone=''):
        error = cls.configuration_error()
        if error:
            return bad_request_response(message=error, status_code=503)
        if amount < cls.minimum_amount:
            return bad_request_response(message='Amount must be greater than zero' if cls.minimum_amount < 1 else 'Amount must be at least ₦1')
        transaction = Transaction.objects.create(
            amount=amount, transaction_type='DONATION', payment_gateway=cls.gateway,
            response={'name': name, 'email': email, 'phone': phone},
        )
        return cls.initialize(transaction, email, request.data.get('redirect_url'))

    @classmethod
    def apply_payment_success(cls, transaction, data):
        metadata = transaction.response or {}
        if transaction.transaction_type != 'DONATION' and transaction.user:
            id_card, _ = IDCard.objects.get_or_create(user=transaction.user)
            charged_years = max(1, int(metadata.get('charged_years') or 1))
            arrears_years = max(0, int(metadata.get('arrears_years') or 0))
            id_card.is_active = True
            id_card.first_time = False
            id_card.expired = False
            if transaction.transaction_type == 'RENEWAL' and arrears_years > 1:
                id_card.expired_at = cls.next_may_31()
            else:
                id_card.expired_at = cls.expiry_after_payment(charged_years)
            id_card.save()
            transaction.user.membership_expiry = id_card.expired_at
            transaction.user.is_active = True
            transaction.user.save(update_fields=['membership_expiry', 'is_active', 'updated_at'])
        transaction.status = 'success'
        transaction.response = {**metadata, cls.gateway: data}
        transaction.save(update_fields=['status', 'response', 'updated_at'])

