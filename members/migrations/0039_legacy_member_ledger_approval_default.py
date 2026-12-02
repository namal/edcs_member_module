from django.db import migrations


def set_legacy_approval_default(apps, schema_editor):
    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return

    member_model = apps.get_model("members", "Member")
    table_name = member_model._meta.db_table
    column_name = "requires_ledger_approval"
    quote_name = connection.ops.quote_name

    with connection.cursor() as cursor:
        if table_name not in connection.introspection.table_names(cursor):
            return
        columns = connection.introspection.get_table_description(cursor, table_name)
        if column_name not in {column.name for column in columns}:
            return
        cursor.execute(
            f"ALTER TABLE {quote_name(table_name)} "
            f"ALTER COLUMN {quote_name(column_name)} SET DEFAULT FALSE"
        )


class Migration(migrations.Migration):
    dependencies = [
        ("members", "0038_csv_import_batches"),
    ]

    operations = [
        migrations.RunPython(set_legacy_approval_default, migrations.RunPython.noop),
    ]
