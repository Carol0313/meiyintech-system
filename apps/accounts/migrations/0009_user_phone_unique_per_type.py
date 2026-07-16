from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0008_alter_address_town_alter_address_village_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='user',
            name='phone',
            field=models.CharField(
                blank=True,
                max_length=20,
                null=True,
                verbose_name='手机号',
            ),
        ),
        migrations.AddConstraint(
            model_name='user',
            constraint=models.UniqueConstraint(
                condition=Q(phone__isnull=False) & ~Q(phone=''),
                fields=('phone', 'user_type'),
                name='accounts_user_unique_phone_per_type',
            ),
        ),
    ]
