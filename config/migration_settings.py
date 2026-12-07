from config.base_settings import *  # noqa: F403
from config.base_settings import DEBUG
from config.env import MIGRATION_DATABASE_USERNAME, read_database_url

DATABASES = {
    "default": read_database_url(DEBUG, expected_username=MIGRATION_DATABASE_USERNAME)
}
