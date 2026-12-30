"""PostgreSQL minor-version patch upgrade review. No server is stopped."""

from backend.services.postgres_patch.minor_upgrade import (
    format_upgrade_review,
    read_current_server,
    review_minor_upgrade,
    verify_upgraded_server,
)
from desktop.views.patch_view import uses_postgres_patch_workflow
from types import SimpleNamespace


def _server(version="16.9", directory="/data/postgresql/16.9", port="5432", recovery=False):
    def query(_sql: str):
        return [
            {
                "server_version": version,
                "data_directory": directory,
                "port": port,
                "in_recovery": recovery,
                "database_count": 4,
                "role_count": 6,
            }
        ]

    return read_current_server(query)


def _ready(**overrides):
    values = dict(
        target_version="16.14",
        new_data_directory="/data/postgresql/16.14",
        backup_confirmed=True,
        compatibility_confirmed=True,
        rollback_confirmed=True,
        maintenance_confirmed=True,
    )
    values.update(overrides)
    return review_minor_upgrade(_server(), **values)


def test_minor_upgrade_review_uses_basebackup_and_not_pg_upgrade():
    review = _ready()
    text = format_upgrade_review(review)

    assert review.ready is True
    assert review.pg_upgrade_required is False
    assert "pg_basebackup" in text
    assert "pg_upgrade required: no" in text
    assert "/data/postgresql/16.14" in text
    assert "does not stop the server" in text


def test_major_upgrade_is_refused():
    review = _ready(target_version="17.1")

    assert review.ready is False
    assert any("major upgrade" in item and "pg_upgrade" in item for item in review.blockers)


def test_missing_production_gates_keep_the_upgrade_closed():
    review = _ready(backup_confirmed=False, maintenance_confirmed=False)

    assert review.ready is False
    assert any("backup" in item for item in review.blockers)
    assert any("maintenance window" in item for item in review.blockers)


def test_standby_and_same_data_directory_are_refused():
    standby = review_minor_upgrade(
        _server(recovery=True),
        target_version="16.14",
        new_data_directory="/data/postgresql/16.14",
        backup_confirmed=True,
        compatibility_confirmed=True,
        rollback_confirmed=True,
        maintenance_confirmed=True,
    )
    same_dir = _ready(new_data_directory="/data/postgresql/16.9")

    assert standby.ready is False
    assert any("recovery" in item for item in standby.blockers)
    assert same_dir.ready is False


def test_temporary_port_must_differ_from_the_current_port():
    review = _ready(test_port="5432")

    assert review.ready is False
    assert any("temporary test port" in item for item in review.blockers)


def test_verification_checks_version_directory_and_port():
    def query(_sql: str):
        return [
            {
                "server_version": "16.14",
                "data_directory": "/data/postgresql/16.14",
                "port": "5432",
                "in_recovery": False,
                "database_count": 4,
                "role_count": 6,
            }
        ]

    text = verify_upgraded_server(
        query,
        target_version="16.14",
        data_directory="/data/postgresql/16.14",
        port=5432,
    )
    assert "match the reviewed patch upgrade" in text


def test_patch_upgrade_review_is_only_for_postgresql():
    postgres = SimpleNamespace(db_type=SimpleNamespace(value="postgresql"))
    mysql = SimpleNamespace(db_type=SimpleNamespace(value="mysql"))
    assert uses_postgres_patch_workflow(postgres) is True
    assert uses_postgres_patch_workflow(mysql) is False
