"""TiDB-compatible overlay for SimpleJWT's initial blacklist migration."""

from importlib import import_module

from django.db import migrations, models


_upstream = import_module(
    'rest_framework_simplejwt.token_blacklist.migrations.0001_initial'
).Migration
_operations = list(_upstream.operations)

_token_add = _operations[2]
if not (
    isinstance(_token_add, migrations.AddField)
    and _token_add.model_name == 'blacklistedtoken'
    and _token_add.name == 'token'
    and isinstance(_token_add.field, models.OneToOneField)
):
    raise RuntimeError(
        'Unexpected SimpleJWT token_blacklist.0001_initial operation layout.'
    )

_, _, field_args, field_kwargs = _token_add.field.deconstruct()
field_kwargs.pop('unique', None)
field_kwargs.update(db_constraint=False, db_index=False)
_column_only_field = models.ForeignKey(*field_args, **field_kwargs)

_operations[2] = migrations.AddField(
    model_name=_token_add.model_name,
    name=_token_add.name,
    field=_column_only_field,
)
_operations.insert(
    3,
    migrations.AlterField(
        model_name=_token_add.model_name,
        name=_token_add.name,
        field=_token_add.field.clone(),
    ),
)


class Migration(_upstream):
    operations = _operations
