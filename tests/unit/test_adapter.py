"""Offline checks of the adapter: no connection to opteryx.app is made."""

from pathlib import Path

import pytest
from dbt_common.clients import agate_helper
from dbt.adapters.opteryx import Plugin
from dbt.adapters.opteryx.column import OpteryxColumn
from dbt.adapters.opteryx.connections import OpteryxConnectionManager
from dbt.adapters.opteryx.connections import OpteryxCredentials
from dbt.adapters.opteryx.impl import OpteryxAdapter
from dbt.adapters.opteryx.relation import OpteryxRelation

PROJECT = Path(__file__).parent.parent / "integration" / "project"


def test_plugin_registers_the_opteryx_adapter():
    assert Plugin.adapter is OpteryxAdapter
    assert Plugin.credentials is OpteryxCredentials
    assert (Path(Plugin.include_path) / "macros" / "adapters.sql").is_file()


def test_workspace_and_collection_alias_database_and_schema():
    creds = OpteryxCredentials.from_dict(
        OpteryxCredentials.translate_aliases(
            {"workspace": "personal", "collection": "alice", "user": "alice", "token": "t"}
        )
    )
    assert (creds.database, creds.schema) == ("personal", "alice")
    assert creds.type == "opteryx"
    assert (creds.host, creds.port, creds.ssl) == ("opteryx.app", 443, True)


def test_seed_types_are_ones_opteryx_cast_accepts():
    # dbt's own type inference, as seeds use it.
    table = agate_helper.table_from_rows(
        [
            ["a", "7", "1.5", "true", "2024-01-01", "2024-01-01 10:00:00"],
            ["b", "42", "2.25", "false", "2024-01-02", "2024-01-02 11:00:00"],
        ],
        ["text", "int", "float", "bool", "date", "ts"],
    )
    assert [OpteryxAdapter.convert_type(table, i) for i in range(6)] == [
        "VARCHAR",
        "INTEGER",
        "FLOAT",
        "BOOLEAN",
        "DATE",
        "TIMESTAMP",
    ]


def test_string_columns_cast_to_a_type_opteryx_accepts():
    # unit-test fixtures cast each given value to the column's data_type
    assert OpteryxAdapter.Column is OpteryxColumn
    for dtype in ("VARCHAR", "varchar", "text", "character varying"):
        assert OpteryxColumn("c", dtype).data_type == "VARCHAR"
    assert OpteryxColumn.from_description("c", "character varying(10)").data_type == "VARCHAR"


def test_declared_incremental_strategies():
    assert OpteryxAdapter.valid_incremental_strategies(None) == ["append", "merge", "delete+insert"]


def test_cancel_is_refused_not_ignored():
    assert OpteryxAdapter.is_cancelable() is False
    with pytest.raises(NotImplementedError):
        OpteryxConnectionManager.cancel(None, None)


def test_empty_relations_do_not_filter_on_a_bare_literal():
    # Opteryx refuses `WHERE false`; dbt's `--empty` and its schema-only subquery
    # (unit tests, column introspection) both emit it by default.
    assert OpteryxAdapter.Relation is OpteryxRelation
    relation = OpteryxRelation.create(database="ws", schema="coll", identifier="t")
    empty = relation.incorporate(limit=0).render_limited()
    assert "where 1 = 0 limit 0" in empty
    assert "where false" not in empty.lower()
    # Any other limit, and no limit, are dbt's own renders.
    assert relation.render_limited() == relation.render()
    assert "limit 5" in relation.incorporate(limit=5).render_limited()

    macros = (Path(Plugin.include_path) / "macros" / "adapters.sql").read_text()
    override = macros.split("opteryx__get_empty_subquery_sql", 1)[1].split("endmacro", 1)[0]
    assert "where 1 = 0" in override
    assert "where false" not in override.lower().split("-#}", 1)[1]


def test_macros_never_select_an_untyped_null():
    # A bare NULL is a NULL-typed column, and OData (which opteryx-sqlalchemy reads
    # every result from, since 0.0.17) refuses to read one back: get_columns_in_relation
    # failed that way, breaking every unit test (docs notebook, 2026-12-14).
    import re

    bare = re.compile(r"(?<!CAST\()\bNULL\b", re.IGNORECASE)
    comparison = re.compile(r"\bIS\s+(NOT\s+)?NULL\b", re.IGNORECASE)
    comment = re.compile(r"\{#.*?#\}", re.DOTALL)
    for path in sorted((Path(Plugin.include_path) / "macros").rglob("*.sql")):
        sql = comparison.sub("", comment.sub("", path.read_text()))
        found = [line.strip() for line in sql.splitlines() if bare.search(line)]
        assert not found, f"{path.name} selects an untyped NULL; write CAST(NULL AS <type>): {found}"


def test_integration_project_parses(tmp_path, monkeypatch):
    from dbt.cli.main import dbtRunner

    for name, value in {
        "CLIENT_ID": "unit",
        "CLIENT_SECRET": "unit",
        "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
    }.items():
        monkeypatch.setenv(name, value)
    result = dbtRunner().invoke(
        [
            "parse",
            "--project-dir", str(PROJECT),
            "--profiles-dir", str(PROJECT),
            "--target-path", str(tmp_path / "target"),
            "--log-path", str(tmp_path / "logs"),
        ]
    )
    assert result.success, result.exception


def test_integration_teardown_drops_only_what_the_project_builds(tmp_path, monkeypatch):
    # The target schema can be a person's own personal.<user>, so their tables must survive.
    from dbt.cli.main import dbtRunner
    from sqlalchemy_dialect import dbapi

    ours = {
        "customers": "TABLE",
        "stg_customers": "VIEW",
        "customers_merge__dbt_tmp": "TABLE",
        "customers_by_country_counts__dbt_tmp": "TABLE",  # built by a unit test
        "nations_per_region__dbt_backup": "TABLE",
        "hook_log": "TABLE",
    }
    theirs = {"planets": "TABLE", "customers_2025": "TABLE", "my_view": "VIEW"}
    statements = []

    class Cursor:
        rowcount = -1
        statement_handle = "stub"
        description = None
        rows = ()

        def execute(self, sql, *args):
            statements.append(" ".join(sql.split()))
            self.description, self.rows = None, []
            if "information_schema.tables" in sql:
                names = ("database", "name", "schema", "type")
                self.description = [(n, "VARCHAR", None, None, None, None, None) for n in names]
                self.rows = [
                    ("ws", name, "coll", "view" if kind == "VIEW" else "table")
                    for name, kind in {**ours, **theirs}.items()
                ]

        def fetchall(self):
            return self.rows

        def close(self):
            pass

    class Handle:
        def cursor(self):
            return Cursor()

        def close(self):
            pass

        commit = rollback = close

    monkeypatch.setattr(dbapi, "connect", lambda **kwargs: Handle())
    for name, value in {
        "CLIENT_ID": "unit",
        "CLIENT_SECRET": "unit",
        "OPTERYX_WORKSPACE": "ws",
        "OPTERYX_COLLECTION": "coll",
        "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
    }.items():
        monkeypatch.setenv(name, value)
    result = dbtRunner().invoke(
        [
            "run-operation", "drop_project_relations",
            "--project-dir", str(PROJECT),
            "--profiles-dir", str(PROJECT),
            "--target-path", str(tmp_path / "target"),
            "--log-path", str(tmp_path / "logs"),
        ]
    )
    assert result.success, result.exception

    dropped = [s.split(" /*")[0].replace('"', "") for s in statements if s.startswith("DROP")]
    assert sorted(dropped) == sorted(
        f"DROP {kind.lower()} IF EXISTS ws.coll.{name}" for name, kind in ours.items()
    )
