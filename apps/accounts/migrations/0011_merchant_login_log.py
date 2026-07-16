import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('accounts', '0010_customer_service_design_layout'),
    ]

    operations = [
        migrations.CreateModel(
            name='MerchantLoginLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('role_name', models.CharField(blank=True, max_length=50, verbose_name='岗位编码')),
                ('role_label', models.CharField(blank=True, max_length=50, verbose_name='岗位名称')),
                ('login_method', models.CharField(choices=[('password', '账号密码'), ('phone_code', '手机验证码'), ('manual_choice', '身份选择')], default='password', max_length=20, verbose_name='登录方式')),
                ('ip_address', models.GenericIPAddressField(blank=True, null=True, verbose_name='IP地址')),
                ('user_agent', models.TextField(blank=True, verbose_name='设备信息')),
                ('created_at', models.DateTimeField(auto_now_add=True, verbose_name='登录时间')),
                ('merchant', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='login_logs', to='accounts.merchant', verbose_name='所属商家')),
                ('role', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='login_logs', to='accounts.role', verbose_name='岗位')),
                ('staff_profile', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='login_logs', to='accounts.staffprofile', verbose_name='员工资料')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='merchant_login_logs', to='accounts.user', verbose_name='登录用户')),
            ],
            options={
                'verbose_name': '商户登录日志',
                'verbose_name_plural': '商户登录日志',
                'ordering': ['-created_at'],
            },
        ),
        migrations.AddIndex(
            model_name='merchantloginlog',
            index=models.Index(fields=['merchant', '-created_at'], name='accounts_me_merchant_9a514c_idx'),
        ),
        migrations.AddIndex(
            model_name='merchantloginlog',
            index=models.Index(fields=['user', '-created_at'], name='accounts_me_user_id_556178_idx'),
        ),
        migrations.AddIndex(
            model_name='merchantloginlog',
            index=models.Index(fields=['role_name', '-created_at'], name='accounts_me_role_na_55944a_idx'),
        ),
    ]
