import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('lab', '0012_scenario_withdrawal_preferences'),
    ]

    operations = [
        migrations.CreateModel(
            name='PlanVariant',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=60)),
                ('retire_age', models.PositiveSmallIntegerField()),
                ('changes', models.JSONField(blank=True, default=dict)),
                ('onetimes', models.JSONField(blank=True, default=list)),
                ('created', models.DateTimeField(auto_now_add=True)),
                ('plan', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='variants', to='lab.scenario')),
            ],
            options={
                'ordering': ['created', 'id'],
            },
        ),
    ]
