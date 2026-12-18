from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('transaction', '0004_remove_remita_choice')]

    operations = [
        migrations.AlterField(
            model_name='transaction',
            name='payment_gateway',
            field=models.CharField(choices=[
                ('firstchekout', 'FirstChekOut'), ('paystack', 'Paystack'),
                ('stripe', 'Stripe'), ('flutterwave', 'Flutterwave'), ('other', 'Other'),
            ], default='other', max_length=20),
        ),
    ]
