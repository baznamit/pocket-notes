from config.base_settings import *  # noqa: F403
from config.base_settings import DEBUG
from config.env import read_database_url

DATABASES = {"default": read_database_url(DEBUG)}
# Django clones this empty, schema-ready database before running test migrations.
DATABASES["default"].setdefault("TEST", {})["TEMPLATE"] = "pocket_notes_test_template"
