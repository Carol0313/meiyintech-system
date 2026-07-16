# Generated manually

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('merchant_platform', '0002_factoryinventory_factoryequipmentstatus'),
    ]

    operations = [
        migrations.AddField(
            model_name='factory',
            name='code',
            field=models.CharField(blank=True, choices=[('guangzhou', '??'), ('nantong', '??'), ('foshan', '??'), ('shanghai', '??')], help_text='???????????????????', max_length=20, verbose_name='????'),
        ),
    ]
