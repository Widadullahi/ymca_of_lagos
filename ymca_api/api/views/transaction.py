from rest_framework import generics
from rest_framework.permissions import IsAuthenticated, AllowAny
from rest_framework.throttling import AnonRateThrottle
from django.conf import settings
import hashlib
import hmac
from uuid import UUID
from api.utils.payment.paystack import Paystack
from api.utils.payment.firstchekout import FirstChekout
from api.serializers.donation import DonationInitiateSerializer
from api.utils.response.response_format import success_response, bad_request_response
from account.models import IDCard, User
from transaction.models import Transaction
from api.utils.permissions import IsAppAdmin
from django.db.models import Q, Sum
from django.core.paginator import Paginator
import datetime


def active_gateway():
    return {'firstchekout': FirstChekout, 'paystack': Paystack}.get(settings.PAYMENT_GATEWAY)


def verify_payment(reference):
    try:
        payment = Transaction.objects.only('payment_gateway').get(id=UUID(str(reference)))
    except (ValueError, TypeError, Transaction.DoesNotExist):
        return bad_request_response(message='Transaction not found.')
    gateway = {'firstchekout': FirstChekout, 'paystack': Paystack}.get(payment.payment_gateway)
    if gateway is None:
        return bad_request_response(message='This payment provider is no longer available.')
    return gateway.validate_payment(reference)


class PaymentVerificationThrottle(AnonRateThrottle):
    rate = '30/minute'


class DonationInitiationThrottle(AnonRateThrottle):
    rate = '5/minute'


class StartMembershipDemoView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        if not settings.DEBUG or not settings.ENABLE_DEMO_MEMBERSHIP:
            return bad_request_response(message="Demo activation is disabled", status_code=403)
        id_card, created = IDCard.objects.get_or_create(user=request.user)
        id_card.is_active = True
        id_card.first_time = False
        id_card.expired = False
        id_card.expired_at = datetime.date.today() + datetime.timedelta(days=30)
        id_card.save()
        return success_response(
            message="Payment successful.",
            data={
                "transaction_id": str('demo-id'),
                "success": True,
                "amount": 10,
                "message": "Payment successful."
            }
        )


class ActivateMembershipView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        redirect_url = request.data.get("redirect_url")
        if not redirect_url:
            return bad_request_response(
                message='Redirect URL is required',
            )
        gateway = active_gateway()
        if gateway is None:
            return bad_request_response(message='Online payments are not configured yet.', status_code=503)
        return gateway.charge_user(request, request.user.id, transaction_type='ID')


class RenewMembershipView(generics.GenericAPIView):
    permission_classes = [IsAuthenticated]

    def post(self, request, *args, **kwargs):
        redirect_url = request.data.get("redirect_url")
        if not redirect_url:
            return bad_request_response(
                message='Redirect URL is required',
            )
        gateway = active_gateway()
        if gateway is None:
            return bad_request_response(message='Online payments are not configured yet.', status_code=503)
        return gateway.charge_user(request, request.user.id, transaction_type='RENEWAL')


class VerifyPaymentView(generics.GenericAPIView):
    permission_classes = [AllowAny]
    throttle_classes = [PaymentVerificationThrottle]

    def post(self, request, *args, **kwargs):
        reference = request.data.get('reference')
        if not reference:
            return bad_request_response(
                message='Payment reference is required',
            )
        return verify_payment(reference)


class InitiateDonationView(generics.GenericAPIView):
    permission_classes = [AllowAny]
    throttle_classes = [DonationInitiationThrottle]

    def post(self, request, *args, **kwargs):
        serializer = DonationInitiateSerializer(data=request.data)
        if not serializer.is_valid():
            return bad_request_response(message=serializer.errors)
        
        gateway = active_gateway()
        if gateway is None:
            return bad_request_response(message='Online payments are not configured yet.', status_code=503)
        return gateway.charge_user_for_donation(
            request,
            amount=serializer.validated_data['amount'],
            name=serializer.validated_data['name'],
            email=serializer.validated_data.get('email'),
            phone=serializer.validated_data.get('phone', '')
        )


class PaystackWebhookView(generics.GenericAPIView):
    permission_classes = [AllowAny]

    def post(self, request, *args, **kwargs):
        signature = request.headers.get('x-paystack-signature', '')
        expected = hmac.new(settings.PAYSTACK_SECRET_KEY.encode(), request.body, hashlib.sha512).hexdigest()
        if not settings.PAYSTACK_SECRET_KEY or not hmac.compare_digest(signature, expected):
            return bad_request_response(message='Invalid webhook signature', status_code=401)
        return Paystack.process_webhook(request.data)


class FirstChekoutWebhookView(generics.GenericAPIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, *args, **kwargs):
        secret = settings.FIRSTCHEKOUT_SECRET_KEY
        signature = request.headers.get('X-FirstChekout-Signature', '')
        if not secret or not signature.isascii():
            return bad_request_response(message='Invalid webhook signature', status_code=401)
        expected = hmac.new(secret.encode('utf-8'), request.body, hashlib.sha512).hexdigest()
        if not hmac.compare_digest(signature.lower(), expected):
            return bad_request_response(message='Invalid webhook signature', status_code=401)
        payload = request.data
        if not isinstance(payload, dict):
            return bad_request_response(message='Invalid payment notification')
        reference = payload.get('PaymentReference')
        provider_reference = payload.get('TransactionReference')
        if not reference or not FirstChekout.valid_gateway_reference(provider_reference):
            return bad_request_response(message='Payment reference is required')
        # Signed notifications trigger a server-side requery, never direct fulfillment.
        return FirstChekout.validate_payment(reference, webhook_reference=provider_reference)


class TotalMembersCountView(generics.GenericAPIView):
    permission_classes = []

    def get(self, request, *args, **kwargs):
        return success_response(data={"count": User.objects.count()})


class AdminDonationsView(generics.GenericAPIView):
    permission_classes = [IsAppAdmin]

    def get(self, request):
        donations = Transaction.objects.filter(transaction_type='DONATION').select_related('user').order_by('-created_at')
        search = request.query_params.get('search', '').strip()[:200]
        if search:
            donations = donations.filter(Q(response__name__icontains=search) | Q(response__email__icontains=search) |
                                         Q(id__icontains=search) | Q(user__email__icontains=search))
        summary = {'count': donations.count(), 'received': donations.filter(status='success').aggregate(total=Sum('amount'))['total'] or 0,
                   'pending': donations.filter(status='pending').count(), 'failed': donations.filter(status='failed').count()}
        status = request.query_params.get('status')
        if status:
            if status not in {'success', 'pending', 'failed'}:
                return bad_request_response(message='Invalid donation status')
            donations = donations.filter(status=status)
        page = Paginator(donations, 20).get_page(request.query_params.get('page', 1))
        records = []
        for donation in page:
            metadata = donation.response or {}
            records.append({'id': str(donation.id), 'name': metadata.get('name') or 'Anonymous donor',
                            'email': metadata.get('email') or (donation.user.email if donation.user else ''),
                            'phone': metadata.get('phone', ''), 'amount': str(donation.amount), 'status': donation.status,
                            'reference': metadata.get('reference') or str(donation.id), 'created_at': donation.created_at,
                            'is_test': bool(metadata.get('is_test')), 'error': metadata.get('error', '')})
        return success_response(data={'donations': records, 'summary': summary, 'page': page.number,
                                      'pages': page.paginator.num_pages, 'count': page.paginator.count})
