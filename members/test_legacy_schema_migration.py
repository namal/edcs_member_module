from importlib import import_module
from types import SimpleNamespace
from unittest.mock import Mock

from django.test import SimpleTestCase

migration = import_module(
    "members.migrations.0039_legacy_member_ledger_approval_default"
)


class LegacyApprovalColumnMigrationTests(SimpleTestCase):
    def setUp(self):
        self.cursor = Mock()
        self.cursor.__enter__ = Mock(return_value=self.cursor)
        self.cursor.__exit__ = Mock(return_value=False)
        connection = Mock()
        connection.vendor = "postgresql"
        connection.cursor.return_value = self.cursor
        connection.introspection.table_names.return_value = ["members_member"]
        connection.introspection.get_table_description.return_value = [
            SimpleNamespace(name="requires_ledger_approval")
        ]
        connection.ops.quote_name.side_effect = lambda name: f'"{name}"'
        self.schema_editor = SimpleNamespace(connection=connection)

    def test_sets_default_when_legacy_column_exists(self):
        apps = Mock()
        apps.get_model.return_value._meta.db_table = "members_member"

        migration.set_legacy_approval_default(apps, self.schema_editor)

        self.cursor.execute.assert_called_once_with(
            'ALTER TABLE "members_member" '
            'ALTER COLUMN "requires_ledger_approval" SET DEFAULT FALSE'
        )

    def test_skips_when_legacy_column_is_absent(self):
        apps = Mock()
        apps.get_model.return_value._meta.db_table = "members_member"
        self.schema_editor.connection.introspection.get_table_description.return_value = (
            []
        )

        migration.set_legacy_approval_default(apps, self.schema_editor)

        self.cursor.execute.assert_not_called()
