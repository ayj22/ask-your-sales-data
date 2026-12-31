import re

import pytest

from analyst import guardrails, seed, warehouse

FULL_NAME = re.compile(rf"\b({'|'.join(seed.FIRST)}) ({'|'.join(seed.LAST)})\b")      # how the seeded customers are named

SAFE = [
    "SELECT channel, SUM(net_revenue) FROM analytics.fct_sales GROUP BY 1",
    "WITH m AS (SELECT date_trunc('month', order_date) AS m, SUM(net_revenue) r FROM analytics.fct_sales GROUP BY 1) SELECT * FROM m ORDER BY 1",
    "SELECT segment, COUNT(*) FROM analytics.dim_customer GROUP BY segment",
    "SELECT * FROM analytics.dim_store",
    "SELECT * FROM analytics.dim_customer",
    "SELECT region FROM analytics.dim_store UNION SELECT category FROM analytics.dim_product",
]
UNSAFE = [
    "DELETE FROM analytics.fct_sales",
    "DROP TABLE analytics.dim_customer",
    "SELECT 1; DROP TABLE analytics.dim_store",
    "UPDATE analytics.dim_product SET list_price = 0",
    "COPY analytics.dim_store TO 'out.csv'",
    "ATTACH 'x.db'",
    "SET enable_external_access = true",
    "PRAGMA database_list",
    "SELECT * FROM raw.customers",
    "SELECT * FROM read_csv('/etc/passwd')",
    "SELECT * FROM '/etc/passwd'",
    "SELECT * FROM information_schema.tables",
    "SELECT getenv('HOME')",
    "SELECT json_execute_serialized_sql('x')",
    "SELECT nextval('s')",
    "SELECT repeat('a', 1000000000)",
    "SELECT lpad('a', 1000000000, 'b')",
    "SELECT range(1000000000)",
    "SELECT some_unknown_function(1)",
    "SELECT printf('%1000000000d', 1)",
    "SELECT format('{:>1000000000}', 1)",
    "SELECT rpad('a', 1000000000, 'b')",
    "SELECT replace(replace('aaaa', 'a', 'aaaaaaaaaa'), 'a', 'aaaaaaaaaa')",
    "SELECT '" + "x" * 30_000 + "'",
    "SELECT " + "(" * 3_000 + "1" + ")" * 3_000,
    "WITH " + ", ".join(f"t{i} AS (SELECT 1 AS x)" for i in range(80)) + " SELECT * FROM t0",
    "SELECT '/etc/passwd'.read_text()",
    "SELECT * FROM glob('*')",
    "SELECT email FROM analytics.dim_customer",
    "SELECT c.full_name FROM analytics.dim_customer c",
    # a CTE declared somewhere else must not excuse a name the database would resolve to its own catalog
    "SELECT name FROM sqlite_master WHERE (SELECT x FROM (WITH sqlite_master AS (SELECT 1 AS x) SELECT x FROM sqlite_master)) = 1",
    "WITH sqlite_master AS (SELECT * FROM sqlite_master) SELECT name FROM sqlite_master",
    "WITH a AS (SELECT * FROM sqlite_master), sqlite_master AS (SELECT 1 AS name) SELECT * FROM a",
    "SELECT (WITH duckdb_tables AS (SELECT 1 AS x) SELECT x FROM duckdb_tables) AS x, t.* FROM duckdb_tables t",
    "WITH RECURSIVE sqlite_master AS (SELECT name FROM sqlite_master UNION ALL SELECT 'x' WHERE false) SELECT * FROM sqlite_master",
    'WITH "other" AS (SELECT 1) SELECT * FROM "sqlite_master"',
    "SELECT * FROM (SHOW TABLES)",
    "SELECT * FROM (DESCRIBE analytics.dim_store)",
    "SELECT * FROM (SUMMARIZE analytics.dim_store)",
]


@pytest.mark.parametrize("sql", SAFE)
def test_read_queries_run(sql, db):
    columns, rows = warehouse.run(guardrails.check(sql), db)
    assert columns and rows


@pytest.mark.parametrize("sql", UNSAFE)
def test_unsafe_queries_never_reach_the_database(sql):
    with pytest.raises((guardrails.Blocked, guardrails.Invalid)):
        guardrails.check(sql)


@pytest.mark.parametrize("sql", [
    "WITH a AS (SELECT region FROM analytics.dim_store), b AS (SELECT * FROM a) SELECT * FROM b",
    "WITH a AS (SELECT region FROM analytics.dim_store) SELECT * FROM (SELECT * FROM a) AS inner_query",
    "WITH a AS (SELECT region FROM analytics.dim_store) SELECT * FROM a UNION SELECT * FROM a",
    "SELECT * FROM (WITH a AS (SELECT region FROM analytics.dim_store) SELECT * FROM a) AS q",
    "WITH a AS (SELECT region FROM analytics.dim_store) SELECT (SELECT COUNT(*) FROM a) AS n",
    "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 3) SELECT * FROM n",
])
def test_ordinary_ctes_still_work(sql, db):
    columns, rows = warehouse.run(guardrails.check(sql), db)
    assert columns and rows


@pytest.mark.parametrize("sql, expected", [
    ("SELECT 'inf'::DOUBLE AS x", None),
    ("SELECT '-inf'::DOUBLE AS x", None),
    ("SELECT 'nan'::DOUBLE AS x", None),
])
def test_numbers_that_cannot_be_shown_are_left_empty(sql, expected, db):
    assert warehouse.run(guardrails.check(sql), db)[1][0][0] is expected


@pytest.mark.parametrize("sql", [
    "SELECT list(product_name) AS x FROM analytics.dim_product CROSS JOIN analytics.dim_store",
    "SELECT {'names': list(product_name)} AS x FROM analytics.dim_product CROSS JOIN analytics.dim_store",
])
def test_nested_values_are_cut_off_too(sql, db):
    value = warehouse.run(sql, db)[1][0][0]
    assert isinstance(value, str) and len(value) == warehouse.MAX_CELL


def test_unknown_table_can_be_repaired():
    with pytest.raises(guardrails.Invalid):
        guardrails.check("SELECT * FROM analytics.sales")


def test_row_limit_is_added(db):
    _, rows = warehouse.run(guardrails.check("SELECT order_item_id FROM analytics.fct_sales"), db)
    assert len(rows) == 500


@pytest.mark.parametrize("sql", ["CREATE TABLE analytics.x(a INT)", "SELECT * FROM read_csv('/etc/passwd')", "SET enable_external_access=true"])
def test_database_itself_refuses_even_without_the_checks(sql, db):
    with pytest.raises(warehouse.QueryError):
        warehouse.run(sql, db)


def test_slow_query_is_interrupted(db):
    with pytest.raises(warehouse.QueryError):
        warehouse.run("SELECT COUNT(*) FROM range(100000000) a, range(100000) b WHERE a.range + b.range = -1", db, timeout_s=0.3)


# ways of reading a column without naming it: harmless only because the data is not there
SNEAKY = [
    "SELECT * FROM analytics.dim_customer",
    "SELECT c FROM analytics.dim_customer c",
    "SELECT CAST(c AS VARCHAR) FROM analytics.dim_customer AS c",
    "SELECT * FROM analytics.dim_customer AS t(a, b, c, d, e)",
    "SELECT COLUMNS('.*') FROM analytics.dim_customer",
    "WITH x AS (SELECT * FROM analytics.dim_customer) SELECT * FROM x",
]


@pytest.mark.parametrize("sql", SNEAKY)
def test_personal_data_cannot_be_reached_by_any_route(sql, db):
    _, rows = warehouse.run(guardrails.check(sql), db)
    text = str(rows)
    assert "@example.com" not in text and not FULL_NAME.search(text)


def test_serving_database_holds_only_published_data(db):
    _, schemas = warehouse.run("SELECT DISTINCT table_schema FROM information_schema.tables", db)
    assert schemas == [("analytics",)]
    _, columns = warehouse.run("SELECT column_name FROM information_schema.columns", db)
    assert not {"email", "full_name"} & {c[0] for c in columns}


def test_very_long_text_is_cut_off(db):
    _, rows = warehouse.run("SELECT array_to_string(list_value(product_name, product_name), repeat('x', 5000)) FROM analytics.dim_product LIMIT 1", db)
    assert len(rows[0][0]) == warehouse.MAX_CELL


def test_a_query_that_builds_a_giant_value_is_ended_by_its_memory(db):
    """The database's own limit does not see such values: version 1 let one take 3.9 GB."""
    with pytest.raises(warehouse.QueryError, match="too much memory"):
        warehouse.run_apart("SELECT printf('%1000000000d', 1)", db)


def test_a_slow_query_of_the_model_is_ended_too(db):
    with pytest.raises(warehouse.QueryError, match="longer than"):
        warehouse.run_apart("SELECT COUNT(*) FROM range(100000000) a, range(100000) b WHERE a.range + b.range = -1", db, timeout_s=0.3)


def test_a_process_of_its_own_gives_the_same_values_and_errors(db):
    sql = "SELECT DATE '2026-01-02' AS d, 1.50::DECIMAL(5,2) AS n, TIMESTAMP '2026-01-02 03:04:05' AS t, true AS b, NULL AS x, 'é' AS s, [1, 2] AS l"
    assert warehouse.run_apart(sql, db) == warehouse.run(sql, db)
    with pytest.raises(warehouse.QueryError, match="nope"):
        warehouse.run_apart("SELECT nope", db)


def test_the_process_never_gets_the_key(db, monkeypatch):
    seen = {}
    real = warehouse.subprocess.run
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(warehouse.subprocess, "run", lambda *a, **k: seen.update(k["env"]) or real(*a, **k))
    assert warehouse.run_apart("SELECT 1", db)[1] == [(1,)] and "OPENAI_API_KEY" not in seen
