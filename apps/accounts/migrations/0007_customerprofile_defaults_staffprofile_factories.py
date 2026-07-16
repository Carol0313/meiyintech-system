# Generated manually

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('merchant_platform', '0002_factoryinventory_factoryequipmentstatus'),
        ('accounts', '0006_address_town_village'),
    ]

    operations = [
        migrations.AddField(
            model_name='customerprofile',
            name='customer_category',
            field=models.CharField(blank=True, choices=[('printing', '??'), ('oem', '???')], max_length=20, verbose_name='????'),
        ),
        migrations.AddField(
            model_name='customerprofile',
            name='default_ship_deadline',
            field=models.CharField(blank=True, choices=[('before_9', '9????'), ('before_6', '6????'), ('same_day', '??')], max_length=20, verbose_name='??????'),
        ),
        migrations.AddField(
            model_name='customerprofile',
            name='default_special_requests',
            field=models.TextField(blank=True, verbose_name='??????'),
        ),
        migrations.AddField(
            model_name='staffprofile',
            name='allowed_factories',
            field=models.ManyToManyField(blank=True, related_name='authorized_staff', to='merchant_platform.factory', verbose_name='?????'),
        ),
    ]
