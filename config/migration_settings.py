from config.base_settings import *  # noqa: F403
from config.base_settings import DEBUG
from config.database_roles import MIGRATION_DATABASE_USERNAME
from config.env import read_database_url

DATABASES = {
    "default": read_database_url(DEBUG, expected_username=MIGRATION_DATABASE_USERNAME)
}
