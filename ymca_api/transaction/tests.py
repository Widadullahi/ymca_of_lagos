from django.test import TestCase, override_settings
from django.test import RequestFactory
from unittest.mock import patch, Mock
import datetime
from uuid import uuid4

from account.models import User, IDCard
from transaction.models import Transaction
from api.utils.payment.paystack import Paystack


class PaystackUtilityTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        # Create test user
        self.user = User.objects.create_user(
            email='test@example.com',
            password='testpass123',
            first_name='Test',
            last_name='User',
            phone_number='08012345678'
        )
        # Create ID card for user
        self.id_card = IDCard.objects.create(
            user=self.user,
            id_number='LYA1234567'
        )

    def test_next_may_31(self):
        """Test that next May 31 is calculated correctly"""
        # Test with current year
        test_date = datetime.date(2024, 6, 1)
        result = Paystack.next_may_31(test_date)
        self.assertEqual(result, datetime.date(2025, 5, 31))

        # Test before May 31
        test_date = datetime.date(2024, 3, 15)
        result = Paystack.next_may_31(test_date)
        self.assertEqual(result, datetime.date(2025, 5, 31))

    def test_expiry_after_payment(self):
        """Test expiry date calculation for multiple years"""
        test_date = datetime.date(2024, 6, 1)
        result = Paystack.expiry_after_payment(1, test_date)
        self.assertEqual(result, datetime.date(2025, 5, 31))

        result = Paystack.expiry_after_payment(3, test_date)
        self.assertEqual(result, datetime.date(2027, 5, 31))

    def test_get_member_prefix(self):
        """Test member prefix detection from ID number"""
        # Test LYA prefix
        self.id_card.id_number = 'LYA1234567'
        self.id_card.save()
        prefix = Paystack.get_member_prefix(self.user)
        self.assertEqual(prefix, 'LYA')

        # Test LYY prefix
        self.id_card.id_number = 'LYY7654321'
        self.id_card.save()
        prefix = Paystack.get_member_prefix(self.user)
        self.assertEqual(prefix, 'LYY')

        # Test no prefix
        self.id_card.id_number = 'OTHER123'
        self.id_card.save()
        prefix = Paystack.get_member_prefix(self.user)
        self.assertEqual(prefix, '')

    def test_is_honorary_or_life(self):
        """Test honorary/life member detection"""
        # Test regular member
        self.user.membership_type = 'full'
        self.user.save()
        self.assertFalse(Paystack.is_honorary_or_life(self.user))

        # Test honorary member
        self.user.membership_type = 'honorary'
        self.user.save()
        self.assertTrue(Paystack.is_honorary_or_life(self.user))

        # Test life member
        self.user.membership_type = 'life'
        self.user.save()
        self.assertTrue(Paystack.is_honorary_or_life(self.user))

    def test_get_membership_amount(self):
        """Test membership amount calculation"""
        # Test LYA first payment
        self.id_card.id_number = 'LYA1234567'
        self.id_card.save()
        amount = Paystack.get_membership_amount(self.user, renew=False)
        self.assertEqual(amount, 3000)

        # Test LYA renewal
        amount = Paystack.get_membership_amount(self.user, renew=True)
        self.assertEqual(amount, 2500)

        # Test LYY first payment
        self.id_card.id_number = 'LYY1234567'
        self.id_card.save()
        amount = Paystack.get_membership_amount(self.user, renew=False)
        self.assertEqual(amount, 2500)

        # Test LYY renewal
        amount = Paystack.get_membership_amount(self.user, renew=True)
        self.assertEqual(amount, 2000)

        # Test honorary member
        self.user.membership_type = 'honorary'
        self.user.save()
        amount = Paystack.get_membership_amount(self.user, renew=False)
        self.assertEqual(amount, 0)

    def test_calculate_activation_amount(self):
        """Test activation amount calculation for multiple years"""
        self.id_card.id_number = 'LYA1234567'
        self.id_card.save()

        # 1 year activation
        amount = Paystack.calculate_activation_amount(self.user, 1)
        self.assertEqual(amount, 3000)

        # 3 years activation
        amount = Paystack.calculate_activation_amount(self.user, 3)
        # First year: 3000, next 2 years: 2500 each = total 8000
        self.assertEqual(amount, 8000)

    def test_calculate_renewal_amount(self):
        """Test renewal amount calculation for multiple years"""
        self.id_card.id_number = 'LYA1234567'
        self.id_card.save()

        # 1 year renewal
        amount = Paystack.calculate_renewal_amount(self.user, 1)
        self.assertEqual(amount, 2500)

        # 2 years renewal
        amount = Paystack.calculate_renewal_amount(self.user, 2)
        self.assertEqual(amount, 5000)

    def test_calculate_arrears_years(self):
        """Test arrears years calculation"""
        today = datetime.date.today()

        # Test not expired
        self.id_card.expired_at = today + datetime.timedelta(days=30)
        self.id_card.save()
        arrears = Paystack.calculate_arrears_years(self.user, today)
        self.assertEqual(arrears, 1)

        # Test expired 1 year ago
        self.id_card.expired_at = datetime.date(today.year - 1, 5, 30)
        self.id_card.save()
        arrears = Paystack.calculate_arrears_years(self.user, today)
        self.assertEqual(arrears, 1)

        # Test expired 2 years ago
        self.id_card.expired_at = datetime.date(today.year - 2, 5, 30)
        self.id_card.save()
        arrears = Paystack.calculate_arrears_years(self.user, today)
        self.assertEqual(arrears, 2)


@override_settings(PAYMENT_GATEWAY='paystack', PAYSTACK_SECRET_KEY='sk_test_example')
class PaystackPaymentTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()  # Isolate DRF throttling state between tests; leave production limits intact.
        from rest_framework.test import APIClient
        self.client = APIClient()
        self.user = User.objects.create_user(email='member@example.com', password='testpass123', first_name='Test', last_name='Member')
        IDCard.objects.create(user=self.user, id_number='LYA1234567')

    def verified_data(self, transaction, **overrides):
        return {'reference': str(transaction.id), 'amount': int(transaction.amount * 100),
                'currency': 'NGN', 'status': 'success', **overrides}

    @patch('api.utils.payment.paystack.requests.post')
    def test_membership_initializes_paystack(self, post):
        post.return_value = Mock(ok=True)
        post.return_value.json.return_value = {'status': True, 'data': {'authorization_url': 'https://checkout.paystack.com/test'}}
        self.client.force_authenticate(self.user)
        response = self.client.post('/api/v1/membership/activation', {'redirect_url': 'https://example.com/payment', 'years': 2}, format='json')
        self.assertEqual(response.status_code, 200)
        transaction = Transaction.objects.get()
        self.assertEqual(transaction.payment_gateway, 'paystack')
        metadata = post.call_args.kwargs['json']['metadata']
        self.assertEqual(metadata['description'], 'YMCA Lagos - Membership Activation')
        fields = {field['display_name']: field['value'] for field in metadata['custom_fields']}
        self.assertEqual(fields['Payment Type'], 'Membership Activation')
        self.assertEqual(fields['Membership Number'], 'LYA1234567')
        self.assertEqual(fields['Years Paid'], 2)
        self.assertEqual(transaction.amount, 5500)
        self.assertEqual(post.call_args.kwargs['json']['amount'], 550000)
        self.assertEqual(response.data['data']['payment_reference'], str(transaction.id))

    @patch('api.utils.payment.paystack.requests.post')
    def test_renewal_charges_arrears_for_youth_member(self, post):
        card = self.user.idcard
        card.id_number = 'LYY1234567'
        card.expired_at = datetime.date(datetime.date.today().year - 2, 5, 31)
        card.save()
        post.return_value = Mock(ok=True)
        post.return_value.json.return_value = {'status': True, 'data': {'authorization_url': 'https://checkout.paystack.com/test'}}
        self.client.force_authenticate(self.user)
        response = self.client.post('/api/v1/membership/renewal', {'redirect_url': 'https://example.com/payment', 'years': 1}, format='json')
        self.assertEqual(response.status_code, 200)
        transaction = Transaction.objects.get()
        self.assertEqual(transaction.amount, 4000)
        metadata = post.call_args.kwargs['json']['metadata']
        self.assertEqual(metadata['description'], 'YMCA Lagos - Membership Renewal')
        self.assertEqual(metadata['transaction_type'], 'RENEWAL')
        self.assertEqual(metadata['custom_fields'][0]['value'], 'Membership Renewal')
        self.assertEqual(transaction.response['arrears_years'], 2)
        self.assertEqual(transaction.response['charged_years'], 2)

    @patch('api.utils.payment.paystack.requests.post')
    def test_anonymous_donation_is_recorded(self, post):
        post.return_value = Mock(ok=True)
        post.return_value.json.return_value = {'status': True, 'data': {'authorization_url': 'https://checkout.paystack.com/test'}}
        response = self.client.post('/api/v1/initiate/donation', {'name': 'Donor', 'email': 'donor@example.com', 'phone': '08012345678', 'amount': '1200.50', 'redirect_url': 'https://example.com/payment'}, format='json')
        self.assertEqual(response.status_code, 200)
        transaction = Transaction.objects.get()
        self.assertIsNone(transaction.user)
        self.assertEqual(transaction.response['name'], 'Donor')
        metadata = post.call_args.kwargs['json']['metadata']
        self.assertEqual(metadata['transaction_type'], 'DONATION')
        self.assertEqual(metadata['description'], 'YMCA Lagos - Donation')
        fields = {field['display_name']: field['value'] for field in metadata['custom_fields']}
        self.assertEqual(fields['Payment Type'], 'Donation')
        self.assertEqual(fields['Donor Name'], 'Donor')
        self.assertEqual(fields['YMCA Reference'], str(transaction.id))
        self.assertEqual(transaction.response['custom_fields'], metadata['custom_fields'])
        self.assertEqual(post.call_args.kwargs['json']['amount'], 120050)
        self.assertEqual(post.call_args.kwargs['json']['reference'], str(transaction.id))

    @patch('api.utils.payment.paystack.requests.get')
    def test_donation_verification_does_not_activate_card(self, get):
        transaction = Transaction.objects.create(amount=1000, transaction_type='DONATION', payment_gateway='paystack', response={'name': 'Donor'})
        get.return_value = Mock(ok=True)
        get.return_value.json.return_value = {'status': True, 'data': self.verified_data(transaction)}
        response = self.client.post('/api/v1/payment/verify', {'reference': str(transaction.id)}, format='json')
        self.assertTrue(response.data['data']['success'])
        transaction.refresh_from_db()
        self.assertEqual(transaction.status, 'success')
        self.assertEqual(transaction.response['name'], 'Donor')
        self.assertEqual(IDCard.objects.count(), 1)

    @patch('api.utils.payment.paystack.requests.get')
    def test_verification_rejects_amount_currency_and_reference_mismatch(self, get):
        transaction = Transaction.objects.create(user=self.user, amount=3000, transaction_type='ID', payment_gateway='paystack')
        get.return_value = Mock(ok=True)
        for override in [{'amount': 1}, {'currency': 'USD'}, {'reference': str(uuid4())}]:
            with self.subTest(override=override):
                get.return_value.json.return_value = {'status': True, 'data': self.verified_data(transaction, **override)}
                response = Paystack.validate_payment(str(transaction.id))
                self.assertEqual(response.status_code, 400)
                transaction.refresh_from_db()
                self.assertEqual(transaction.status, 'pending')

    @patch('api.utils.payment.paystack.requests.get')
    def test_membership_verification_is_idempotent(self, get):
        transaction = Transaction.objects.create(user=self.user, amount=5500, transaction_type='ID', payment_gateway='paystack', response={'charged_years': 2})
        get.return_value = Mock(ok=True)
        get.return_value.json.return_value = {'status': True, 'data': self.verified_data(transaction)}
        self.assertEqual(Paystack.validate_payment(str(transaction.id)).status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.membership_expiry, Paystack.expiry_after_payment(2))
        with patch.object(Paystack, 'apply_payment_success') as apply:
            self.assertEqual(Paystack.validate_payment(str(transaction.id)).status_code, 200)
            apply.assert_not_called()

    @patch('api.utils.payment.paystack.requests.get')
    def test_pending_and_failed_are_not_successful(self, get):
        transaction = Transaction.objects.create(amount=1000, transaction_type='DONATION', payment_gateway='paystack')
        get.return_value = Mock(ok=True)
        for status in ['pending', 'failed']:
            get.return_value.json.return_value = {'status': True, 'data': self.verified_data(transaction, status=status)}
            self.assertEqual(Paystack.validate_payment(str(transaction.id)).status_code, 400)
        transaction.refresh_from_db()
        self.assertEqual(transaction.status, 'failed')

    @patch('api.utils.payment.paystack.requests.post')
    def test_initialization_failure_is_recorded(self, post):
        import requests
        post.side_effect = requests.Timeout()
        self.client.post('/api/v1/initiate/donation', {'name': 'Donor', 'email': 'donor@example.com', 'amount': 1000, 'redirect_url': 'https://example.com/payment'}, format='json')
        self.assertEqual(Transaction.objects.get().status, 'failed')

    @patch('api.utils.payment.paystack.Paystack.validate_payment')
    def test_webhook_requires_valid_signature(self, verify):
        import hashlib
        import hmac
        import json
        from api.utils.response.response_format import success_response
        verify.return_value = success_response(data={'success': True})
        body = json.dumps({'event': 'charge.success', 'data': {'reference': str(uuid4())}})
        response = self.client.post('/api/v1/payment/webhook', body, content_type='application/json')
        self.assertEqual(response.status_code, 401)
        verify.assert_not_called()
        signature = hmac.new(b'sk_test_example', body.encode(), hashlib.sha512).hexdigest()
        response = self.client.post('/api/v1/payment/webhook', body, content_type='application/json', HTTP_X_PAYSTACK_SIGNATURE=signature)
        self.assertEqual(response.status_code, 200)
        verify.assert_called_once()

    def test_unknown_reference_and_removed_local_checkout(self):
        response = self.client.post('/api/v1/payment/verify', {'reference': 'invalid'}, format='json')
        self.assertEqual(response.status_code, 400)
        response = self.client.get(f'/api/v1/payment/local-test/{uuid4()}/')
        self.assertEqual(response.status_code, 404)


@override_settings(
    DEBUG=True, PAYMENT_GATEWAY='firstchekout',
    FIRSTCHEKOUT_ENABLED=True, FIRSTCHEKOUT_ENVIRONMENT='sandbox',
    FIRSTCHEKOUT_MERCHANT_ID='test-merchant', FIRSTCHEKOUT_PUBLIC_KEY='sb-pk-test',
    FIRSTCHEKOUT_SECRET_KEY='sb-sk-test', FIRSTCHEKOUT_CLIENT_ID='test-client',
    FIRSTCHEKOUT_CLIENT_SECRET='test-secret',
)
class FirstChekoutPaymentTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()  # Each test gets a fresh throttle counter.
        from rest_framework.test import APIClient
        self.client = APIClient()
        self.user = User.objects.create_user(email='member2@example.com', password='testpass123',
                                             first_name='Test', last_name='Member')
        IDCard.objects.create(user=self.user, id_number='LYA7654321')
        self.donation = {'name': 'Donor', 'email': 'donor@example.com',
                         'amount': '1200.50', 'redirect_url': 'https://example.com/payment'}

    def mock_response(self, payload):
        response = Mock(status_code=200)
        response.json.return_value = payload
        return response

    @patch('api.utils.payment.firstchekout.requests.post')
    def test_checkout_uses_naira_and_server_credentials(self, post):
        post.side_effect = [
            self.mock_response({'isSuccess': True, 'value': {'access_token': 'mock-token'}}),
            self.mock_response({'status': 'OK', 'data': {'transactionReference': 'TX-MOCK1',
                'paymentUrl': 'https://paymentcheckoutui.azurewebsites.net/?code=test'}}),
        ]
        response = self.client.post('/api/v1/initiate/donation', self.donation, format='json')
        self.assertEqual(response.status_code, 200)
        transaction = Transaction.objects.get()
        self.assertEqual(transaction.payment_gateway, 'firstchekout')
        self.assertEqual(transaction.response['firstchekout_reference'], 'TX-MOCK1')
        self.assertTrue(transaction.response['is_test'])
        self.assertIsNone(transaction.user)
        token_call, checkout_call = post.call_args_list
        self.assertTrue(token_call.args[0].endswith('/identityserver/api/v2/Authenticate/token'))
        self.assertEqual(token_call.kwargs['data']['grant_type'], 'client_credentials')
        self.assertTrue(checkout_call.args[0].endswith('/apigateway/api/v1/transactions/paymentLink'))
        self.assertFalse(checkout_call.kwargs['allow_redirects'])
        payload = checkout_call.kwargs['json']
        self.assertEqual(payload['Amount'], 1200.50)
        self.assertEqual(payload['currency'], 'NGN')
        self.assertEqual(payload['paymentReference'], str(transaction.id))
        self.assertEqual(payload['Purpose'], 'YMCA Lagos - Donation')
        self.assertEqual(response.data['data']['payment_gateway'], 'firstchekout')

    @override_settings(FIRSTCHEKOUT_ENABLED=False)
    def test_disabled_gateway_does_not_create_payment(self):
        response = self.client.post('/api/v1/initiate/donation', self.donation, format='json')
        self.assertEqual(response.status_code, 503)
        self.assertFalse(Transaction.objects.exists())

    @override_settings(DEBUG=False)
    def test_sandbox_cannot_be_used_in_production(self):
        response = self.client.post('/api/v1/initiate/donation', self.donation, format='json', secure=True)
        self.assertEqual(response.status_code, 503)
        self.assertFalse(Transaction.objects.exists())

    def pending(self, transaction_type='ID'):
        return Transaction.objects.create(user=self.user if transaction_type != 'DONATION' else None,
            amount=5500, transaction_type=transaction_type, payment_gateway='firstchekout',
            response={'charged_years': 2, 'firstchekout_reference': 'TX-MOCK1',
                      'firstchekout_environment': 'sandbox', 'currency': 'NGN'})

    def verified(self, transaction, **overrides):
        return {'merchantId': 'test-merchant', 'transactionReference': 'TX-MOCK1',
                'paymentReference': str(transaction.id), 'amount': '5500.00',
                'currency': 'NGN', 'status': 'SUCCESS', **overrides}

    @patch('api.utils.payment.firstchekout.FirstChekout.query')
    def test_membership_verification_is_idempotent_and_routes_by_gateway(self, query):
        from api.utils.payment.firstchekout import FirstChekout
        transaction = self.pending()
        query.return_value = self.verified(transaction)
        response = self.client.post('/api/v1/payment/verify', {'reference': str(transaction.id)}, format='json')
        self.assertEqual(response.status_code, 200)
        self.user.refresh_from_db()
        self.assertEqual(self.user.membership_expiry, FirstChekout.expiry_after_payment(2))
        transaction.refresh_from_db()
        self.assertEqual(transaction.status, 'success')
        with patch.object(FirstChekout, 'apply_payment_success') as apply:
            self.assertEqual(FirstChekout.validate_payment(str(transaction.id)).status_code, 200)
            apply.assert_not_called()

    @patch('api.utils.payment.firstchekout.FirstChekout.query')
    def test_donation_success_does_not_create_membership_card(self, query):
        transaction = self.pending('DONATION')
        query.return_value = self.verified(transaction)
        response = self.client.post('/api/v1/payment/verify', {'reference': str(transaction.id)}, format='json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(IDCard.objects.count(), 1)
        transaction.refresh_from_db()
        self.assertEqual(transaction.status, 'success')

    @patch('api.utils.payment.firstchekout.FirstChekout.query')
    def test_verification_rejects_mismatches_and_pending(self, query):
        transaction = self.pending()
        for overrides in [{'amount': '1'}, {'currency': 'USD'}, {'currency': None},
                          {'merchantId': 'wrong'}, {'transactionReference': 'TX-WRONG'},
                          {'paymentReference': str(uuid4())}, {'status': 'PENDING'}]:
            with self.subTest(overrides=overrides):
                query.return_value = self.verified(transaction, **overrides)
                response = self.client.post('/api/v1/payment/verify', {'reference': str(transaction.id)}, format='json')
                self.assertEqual(response.status_code, 400)
                transaction.refresh_from_db()
                self.assertEqual(transaction.status, 'pending')

    @patch('api.utils.payment.firstchekout.FirstChekout.query')
    def test_webhook_signature_and_requery(self, query):
        import hashlib
        import hmac
        import json
        transaction = self.pending()
        query.return_value = self.verified(transaction, status='PENDING')
        body = json.dumps({'PaymentReference': str(transaction.id), 'TransactionReference': 'TX-MOCK1',
                           'Status': 'SUCCESS'})
        url = '/api/v1/payment/firstchekout/webhook'
        response = self.client.post(url, body, content_type='application/json')
        self.assertEqual(response.status_code, 401)
        query.assert_not_called()
        signature = hmac.new(b'sb-sk-test', body.encode(), hashlib.sha512).hexdigest()
        response = self.client.post(url, body, content_type='application/json',
                                    HTTP_X_FIRSTCHEKOUT_SIGNATURE=signature)
        self.assertEqual(response.status_code, 400)
        query.assert_called_once_with('TX-MOCK1')
        transaction.refresh_from_db()
        self.assertEqual(transaction.status, 'pending')

    @patch('api.utils.payment.firstchekout.requests.get')
    @patch('api.utils.payment.firstchekout.requests.post')
    def test_requery_has_merchant_authentication(self, post, get):
        from api.utils.payment.firstchekout import FirstChekout
        transaction = self.pending()
        post.return_value = self.mock_response({'isSuccess': True, 'value': {'access_token': 'mock-token'}})
        get.return_value = self.mock_response({'status': 'OK', 'data': self.verified(transaction)})
        self.assertEqual(FirstChekout.validate_payment(str(transaction.id)).status_code, 200)
        self.assertTrue(get.call_args.args[0].endswith('/transactions/referenceId/TX-MOCK1'))
        self.assertEqual(get.call_args.kwargs['headers']['Merchant-Id'], 'test-merchant')
        self.assertEqual(get.call_args.kwargs['headers']['Secret-Key'], 'sb-sk-test')
        self.assertFalse(get.call_args.kwargs['allow_redirects'])


@override_settings(
    DEBUG=True, PAYMENT_GATEWAY='firstchekout',
    FIRSTCHEKOUT_ENABLED=True, FIRSTCHEKOUT_ENVIRONMENT='sandbox',
    FIRSTCHEKOUT_MERCHANT_ID='test-merchant', FIRSTCHEKOUT_PUBLIC_KEY='sb-pk-test',
    FIRSTCHEKOUT_SECRET_KEY='sb-sk-test', FIRSTCHEKOUT_CLIENT_ID='test-client',
    FIRSTCHEKOUT_CLIENT_SECRET='test-secret',
)
class FirstChekoutSandboxDiagnosticTests(TestCase):
    @patch('api.utils.payment.firstchekout.FirstChekout.query')
    @patch('api.utils.payment.firstchekout.FirstChekout.authorization')
    def test_auth_check_creates_no_transaction_and_does_not_print_credentials(self, auth, query):
        from django.core.management import call_command
        from io import StringIO
        auth.return_value = {'Authorization': 'Bearer private-token'}
        output = StringIO()
        call_command('check_firstchekout_sandbox', stdout=output)
        self.assertIn('authentication succeeded', output.getvalue())
        self.assertNotIn('private-token', output.getvalue())
        self.assertNotIn('test-secret', output.getvalue())
        self.assertFalse(Transaction.objects.exists())
        query.assert_not_called()

    @patch('api.utils.payment.firstchekout.FirstChekout.query')
    @patch('api.utils.payment.firstchekout.FirstChekout.authorization')
    def test_query_checks_currency_and_merchant_without_fulfilling(self, auth, query):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from io import StringIO
        query.return_value = {'merchantId': 'test-merchant', 'transactionReference': 'TX-TEST',
                              'currency': 'NGN', 'status': 'PENDING', 'amount': '100.00'}
        output = StringIO()
        call_command('check_firstchekout_sandbox', transaction_reference='TX-TEST', stdout=output)
        self.assertIn('Currency: NGN', output.getvalue())
        self.assertFalse(Transaction.objects.exists())
        for change in [{'currency': None}, {'currency': 'USD'}, {'merchantId': 'other'}]:
            query.return_value.update(change)
            with self.assertRaises(CommandError):
                call_command('check_firstchekout_sandbox', transaction_reference='TX-TEST', stdout=StringIO())

    @override_settings(FIRSTCHEKOUT_ENVIRONMENT='live', DEBUG=False)
    @patch('api.utils.payment.firstchekout.FirstChekout.authorization')
    def test_command_refuses_live_environment(self, auth):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command('check_firstchekout_sandbox')
        auth.assert_not_called()
