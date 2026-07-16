from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0005_alter_role_permissions'),
    ]

    operations = [
        migrations.AddField(
            model_name='address',
            name='town',
            field=models.CharField(blank=True, max_length=100, verbose_name='??/??'),
        ),
        migrations.AddField(
            model_name='address',
            name='village',
            field=models.CharField(blank=True, max_length=100, verbose_name='?/??'),
        ),
    ]
