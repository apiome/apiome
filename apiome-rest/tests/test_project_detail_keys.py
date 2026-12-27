"""The public fields of a project, checked without a database (REL-15, #8105).

``tests/test_query_budgets_db.py`` holds the live response to the same list, but it needs a database
and so runs only at night: a new field went unseen on pull requests and turned every night red.
"""

from app.models import ProjectSchema
from tests.test_query_budgets_db import PROJECT_DETAIL_KEYS


def test_every_public_project_field_is_listed():
    """A new field is added to the list on purpose, in the pull request that adds it."""
    fields = {field.serialization_alias or name for name, field in ProjectSchema.model_fields.items()}
    assert fields == PROJECT_DETAIL_KEYS
