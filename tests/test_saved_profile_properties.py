"""Saved-connection properties list only the connection form."""

from backend.models.schemas import DatabaseType
from desktop.classic_workspace.properties_panel import connection_form_rows
from desktop.connection_store import SavedServer


def test_connection_form_rows_match_the_fields_typed_for_any_engine():
    server = SavedServer(
        name="MY_SQL_96",
        db_type="mysql",
        host="192.168.1.96",
        port=3306,
        username="user",
        password="secret-db",
        database="mysql",
    )
    rows = {label: (value, secret) for label, value, secret in connection_form_rows(server)}
    assert rows["Connection name"] == ("MY_SQL_96", False)
    assert rows["Database engine"] == ("MYSQL", False)
    assert rows["Host"] == ("192.168.1.96", False)
    assert rows["Port"] == ("3306", False)
    assert rows["DB username"] == ("user", False)
    assert rows["DB password"] == ("secret-db", True)
    assert rows["Db name"] == ("mysql", False)
    assert "Auth database" not in rows
    assert "Linux host" not in rows
    assert "mongodump path" not in rows
    assert "Version" not in rows
    assert "Health" not in rows


def test_mongodb_and_ssh_fields_appear_only_when_they_were_filled():
    server = SavedServer(
        name="Mongodb_Test1",
        db_type=DatabaseType.MONGODB.value,
        host="192.168.1.73",
        port=27018,
        username="admin",
        password="secret-db",
        database="admin",
        auth_database="admin",
        ssh_enabled=True,
        linux_username="mongodb",
        linux_password="secret-linux",
        ssh_host="192.168.1.73",
        ssh_port=22,
        mongodump_path="/usr/bin/mongodump",
        remote_backup_dir="/home/mongodb",
        backup_collection="orders",
    )
    rows = {label: (value, secret) for label, value, secret in connection_form_rows(server)}
    assert rows["Auth database"] == ("admin", False)
    assert rows["Linux host"] == ("192.168.1.73", False)
    assert rows["SSH port"] == ("22", False)
    assert rows["Linux username"] == ("mongodb", False)
    assert rows["Linux password"] == ("secret-linux", True)
    assert "mongodump path" not in rows
    assert "Remote backup directory" not in rows
    assert "Backup collection" not in rows
