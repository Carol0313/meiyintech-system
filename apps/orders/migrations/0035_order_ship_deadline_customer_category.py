# Generated manually

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('orders', '0034_orderitem_depth'),
    ]

    operations = [
        migrations.AddField(
            model_name='order',
            name='customer_category',
            field=models.CharField(blank=True, max_length=20, verbose_name='????'),
        ),
        migrations.AddField(
            model_name='order',
            name='ship_deadline',
            field=models.CharField(blank=True, max_length=20, verbose_name='????'),
        ),
    ]
