from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("members", "0056_account_to_account_transfers")]

    operations = [
        migrations.AddField(
            model_name="ledgerofficerprofile",
            name="lagers",
            field=models.ManyToManyField(
                blank=True,
                related_name="access_profiles",
                to="members.lager",
                verbose_name="shared lager access",
            ),
        ),
    ]
