"""Explicit source-target compatibility matrix.

A pair is listed as implemented only when this application already has a
connector, inspection path, writer, type mapping, and verification path.
Dropdowns must not offer other combinations as if they were operational.
"""

from __future__ import annotations

from dataclasses import dataclass, field

POSTGRESQL = "postgresql"
MYSQL = "mysql"
MSSQL = "mssql"
ORACLE = "oracle"
MONGODB = "mongodb"

_KNOWN_TYPES = (
    POSTGRESQL,
    MYSQL,
    "mariadb",
    "mssql",
    "oracle",
    "sqlite",
    "mongodb",
    "redis",
)


@dataclass(frozen=True)
class PairCapability:
    source: str
    target: str
    schema: bool
    data: bool
    type_conversion: bool
    constraints: bool
    indexes: bool
    views: bool
    programmable_objects: bool
    verification: bool
    engine: str
    limitations: tuple[str, ...] = field(default_factory=tuple)

    @property
    def implemented(self) -> bool:
        return bool(self.engine)

    def summary(self) -> str:
        lines = [
            f"{self.source} to {self.target}.",
            f"Schema: {'yes' if self.schema else 'no'}. Data: {'yes' if self.data else 'no'}.",
            f"Type conversion: {'yes' if self.type_conversion else 'no'}. "
            f"Constraints: {'yes' if self.constraints else 'no'}. Indexes: {'yes' if self.indexes else 'no'}.",
            f"Views: {'yes' if self.views else 'no'}. Programmable objects: {'yes' if self.programmable_objects else 'no'}.",
            f"Verification: {'yes' if self.verification else 'no'}.",
        ]
        if self.limitations:
            lines.append("Limitations: " + " ".join(self.limitations))
        return " ".join(lines)


_PAIRS: dict[tuple[str, str], PairCapability] = {
    (POSTGRESQL, POSTGRESQL): PairCapability(
        source=POSTGRESQL,
        target=POSTGRESQL,
        schema=True,
        data=True,
        type_conversion=False,
        constraints=True,
        indexes=True,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="postgresql",
        limitations=(
            "Public tables only.",
            "Views, materialized views, functions, triggers, policies, extensions, custom types, and non-public schemas are reported and not copied.",
            "Row-count verification is not a restore test.",
        ),
    ),
    (POSTGRESQL, MYSQL): PairCapability(
        source=POSTGRESQL,
        target=MYSQL,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=True,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="postgresql_to_mysql",
        limitations=(
            "Public tables only.",
            "Some PostgreSQL types are converted with possible precision loss.",
            "Views, functions, triggers, sequences, enums, and non-public schemas are not copied.",
            "MySQL DDL commits immediately and is not rolled back.",
            "A PostgreSQL dump does not prove this MySQL target can be restored.",
        ),
    ),
    (POSTGRESQL, MSSQL): PairCapability(
        source=POSTGRESQL,
        target=MSSQL,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="postgresql_to_mssql",
        limitations=(
            "Public tables only.",
            "Tables are created in dbo. Foreign keys, views, procedures, and secondary indexes are not copied.",
            "SQL Server identity columns receive source values through IDENTITY_INSERT.",
        ),
    ),
    (POSTGRESQL, ORACLE): PairCapability(
        source=POSTGRESQL,
        target=ORACLE,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="postgresql_to_oracle",
        limitations=(
            "Public tables only.",
            "Tables are created in the connected Oracle schema. This page does not create a PDB or service.",
            "Foreign keys, views, packages, and secondary indexes are not copied.",
        ),
    ),
    (POSTGRESQL, MONGODB): PairCapability(
        source=POSTGRESQL,
        target=MONGODB,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="postgresql_to_mongodb",
        limitations=(
            "Public tables only. Each table becomes a MongoDB collection of documents.",
            "Primary key values are stored as _id. Views, indexes, users, and foreign keys are not copied.",
        ),
    ),
    (MYSQL, POSTGRESQL): PairCapability(
        source=MYSQL,
        target=POSTGRESQL,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="mysql_to_postgresql",
        limitations=(
            "Base tables in the selected MySQL or MariaDB database only.",
            "Foreign keys, views, routines, and secondary indexes are not copied.",
            "Identity columns become GENERATED BY DEFAULT AS IDENTITY.",
        ),
    ),
    (MYSQL, MSSQL): PairCapability(
        source=MYSQL,
        target=MSSQL,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="mysql_to_mssql",
        limitations=(
            "Base tables in the selected MySQL or MariaDB database only.",
            "Tables are created in dbo. Foreign keys, views, routines, triggers, and secondary indexes are not copied.",
            "SQL Server identity columns receive source values through IDENTITY_INSERT.",
            "MySQL TIME values outside 00:00:00 to 23:59:59 cannot be stored in SQL Server TIME.",
        ),
    ),
    (MYSQL, ORACLE): PairCapability(
        source=MYSQL,
        target=ORACLE,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="mysql_to_oracle",
        limitations=(
            "Base tables in the selected MySQL or MariaDB database only.",
            "Tables are created in the connected Oracle schema. This page does not create a PDB or service.",
            "Foreign keys, views, routines, triggers, and secondary indexes are not copied.",
            "Oracle stores empty strings as NULL, so an empty value in a NOT NULL column stops that table.",
            "MySQL TIME values are stored as text because Oracle has no TIME type.",
        ),
    ),
    (MYSQL, MONGODB): PairCapability(
        source=MYSQL,
        target=MONGODB,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="mysql_to_mongodb",
        limitations=(
            "Base tables in the selected MySQL or MariaDB database only. Each table becomes a MongoDB collection of documents.",
            "Primary key values are stored as _id. Views, indexes, users, and foreign keys are not copied.",
            "JSON columns are stored as nested documents and SET columns as arrays.",
        ),
    ),
    (MSSQL, POSTGRESQL): PairCapability(
        source=MSSQL,
        target=POSTGRESQL,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="mssql_to_postgresql",
        limitations=(
            "dbo tables only.",
            "Foreign keys, views, procedures, and SQL Server-specific types that cannot be mapped are not copied.",
        ),
    ),
    (MSSQL, MYSQL): PairCapability(
        source=MSSQL,
        target=MYSQL,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="mssql_to_mysql",
        limitations=(
            "dbo tables only.",
            "Foreign keys, views, procedures, triggers, and secondary indexes are not copied.",
            "MySQL DDL commits immediately and is not rolled back.",
            "SQL Server identity columns become AUTO_INCREMENT. Source values are kept.",
        ),
    ),
    (MSSQL, ORACLE): PairCapability(
        source=MSSQL,
        target=ORACLE,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="mssql_to_oracle",
        limitations=(
            "dbo tables only.",
            "Tables are created in the connected Oracle schema. This page does not create a PDB or service.",
            "Foreign keys, views, procedures, triggers, and secondary indexes are not copied.",
            "Oracle stores empty strings as NULL, so an empty value in a NOT NULL column stops that table.",
        ),
    ),
    (MSSQL, MONGODB): PairCapability(
        source=MSSQL,
        target=MONGODB,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="mssql_to_mongodb",
        limitations=(
            "dbo tables only. Each table becomes a MongoDB collection of documents.",
            "Primary key values are stored as _id. Views, indexes, users, and foreign keys are not copied.",
        ),
    ),
    (ORACLE, POSTGRESQL): PairCapability(
        source=ORACLE,
        target=POSTGRESQL,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="oracle_to_postgresql",
        limitations=(
            "Tables in the connected Oracle schema only.",
            "Packages, sequences, materialized views, and unmapped types are not copied.",
        ),
    ),
    (MONGODB, POSTGRESQL): PairCapability(
        source=MONGODB,
        target=POSTGRESQL,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="mongodb_to_postgresql",
        limitations=(
            "Each collection becomes a PostgreSQL table with _id TEXT and doc JSONB.",
            "Nested documents are not split into related tables. Indexes and users are not copied.",
        ),
    ),
    (MONGODB, MYSQL): PairCapability(
        source=MONGODB,
        target=MYSQL,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="mongodb_to_mysql",
        limitations=(
            "Each collection becomes a MySQL table with _id VARCHAR and doc LONGTEXT.",
            "Nested documents stay inside doc. Indexes and users are not copied.",
        ),
    ),
    (MONGODB, MSSQL): PairCapability(
        source=MONGODB,
        target=MSSQL,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="mongodb_to_mssql",
        limitations=(
            "Each collection becomes a dbo table with _id NVARCHAR and doc NVARCHAR(MAX).",
            "Nested documents stay inside doc. Indexes and users are not copied.",
        ),
    ),
    (MONGODB, ORACLE): PairCapability(
        source=MONGODB,
        target=ORACLE,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="mongodb_to_oracle",
        limitations=(
            "Each collection becomes a table with _id VARCHAR2 and doc CLOB.",
            "Nested documents stay inside doc. Indexes and users are not copied.",
        ),
    ),
    (ORACLE, MYSQL): PairCapability(
        source=ORACLE,
        target=MYSQL,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="oracle_to_mysql",
        limitations=(
            "Tables in the connected Oracle schema only.",
            "Packages, sequences, views, and unmapped types are not copied.",
        ),
    ),
    (ORACLE, MSSQL): PairCapability(
        source=ORACLE,
        target=MSSQL,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=True,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="oracle_to_mssql",
        limitations=(
            "Tables in the connected Oracle schema only. Tables are created in dbo.",
            "Packages, sequences, views, and unmapped types are not copied.",
        ),
    ),
    (ORACLE, MONGODB): PairCapability(
        source=ORACLE,
        target=MONGODB,
        schema=True,
        data=True,
        type_conversion=True,
        constraints=False,
        indexes=False,
        views=False,
        programmable_objects=False,
        verification=True,
        engine="oracle_to_mongodb",
        limitations=(
            "Each Oracle table becomes a MongoDB collection. One document per row.",
            "Packages, sequences, views, and indexes are not copied.",
        ),
    ),
}


def _norm(value: str) -> str:
    text = (value or "").strip().lower()
    if text == "mariadb":
        return MYSQL
    return text


def pair_capability(source_type: str, target_type: str) -> PairCapability | None:
    return _PAIRS.get((_norm(source_type), _norm(target_type)))


def implemented_pairs() -> tuple[PairCapability, ...]:
    return tuple(_PAIRS.values())


def source_types() -> tuple[str, ...]:
    return tuple(dict.fromkeys(pair.source for pair in _PAIRS.values()))


def target_types_for(source_type: str) -> tuple[str, ...]:
    source = _norm(source_type)
    return tuple(pair.target for pair in _PAIRS.values() if pair.source == source)


def unsupported_pair_reason(source_type: str, target_type: str) -> str | None:
    source = _norm(source_type)
    target = _norm(target_type)
    if (source, target) in _PAIRS:
        return None
    if source == target == "mongodb":
        return (
            "MongoDB-to-MongoDB document migration is not implemented. "
            "MongoDB is not treated as a relational source or target. No collections were copied."
        )
    if "redis" in {source, target}:
        return (
            f"{source}-to-{target} migration is not implemented. "
            "Redis keys are not mapped to tables or collections without an approved mapping. "
            "No data was copied."
        )
    if source in _KNOWN_TYPES and target in _KNOWN_TYPES:
        return (
            f"{source}-to-{target} migration is not implemented. "
            "Registered pairs copy PostgreSQL, MySQL, and SQL Server to each other and to Oracle or MongoDB; "
            "Oracle to PostgreSQL, MySQL, SQL Server, or MongoDB; and MongoDB to PostgreSQL, MySQL, "
            "SQL Server, or Oracle. No schema or data was copied."
        )
    return (
        f"{source}-to-{target} migration is not implemented. "
        "Select a registered pair. No schema or data was copied."
    )


def servers_matching_type(servers: list, db_type: str) -> list:
    """Filter saved connections by stored db_type metadata, not by display name."""
    wanted = _norm(db_type)
    matched = []
    for server in servers:
        actual = _norm(str(getattr(server, "db_type", "") or ""))
        if actual == wanted:
            matched.append(server)
    return matched
