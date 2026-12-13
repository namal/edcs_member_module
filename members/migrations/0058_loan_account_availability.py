from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("members", "0057_shared_lager_access")]

    operations = [
        migrations.AddField(
            model_name="loanaccount",
            name="is_active",
            field=models.BooleanField(default=True, verbose_name="Account enabled"),
        ),
    ]
