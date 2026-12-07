from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('lab', '0010_scenario_default_name'),
    ]

    operations = [
        migrations.AddField(
            model_name='scenario',
            name='share_token',
            field=models.CharField(blank=True, editable=False, max_length=32, null=True, unique=True),
        ),
    ]
