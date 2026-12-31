"""Checks every query before it runs. The model is treated as untrusted: nothing it writes reaches the database unless it is
a single read-only SELECT over the published tables, with no access to files or the network. Personal data is protected one
level lower: it is never copied into the database the agent opens (see publish.py)."""
from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from analyst.config import ROW_LIMIT, SCHEMA
from analyst.semantic import allowed_tables, pii_columns

WRITES = (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Alter, exp.Merge, exp.Command, exp.Copy, exp.Pragma,
          exp.Set, exp.Use, exp.Transaction, exp.Commit, exp.Rollback, exp.Attach, exp.Detach, exp.TruncateTable, exp.Into)
NOT_QUERIES = (exp.Describe, exp.Summarize, exp.Show)      # statements the database also accepts inside a query
# Every function must be on this list, by the name sqlglot gives it. Functions that can build huge values from nothing are left out on purpose:
# printf, format, repeat, lpad, rpad, replace, range, generate_series and the like.
ALLOWED_FUNCTIONS = set("""
    sum count count_if avg min max median mode stddev stddev_pop stddev_samp variance variance_pop variance_samp corr covar_pop covar_samp quantile quantile_cont quantile_disc
    percentile_cont percentile_disc approx_distinct approx_quantile any_value first last arg_max arg_min argmax argmin max_by min_by bool_and bool_or logical_and logical_or string_agg group_concat
    list array_agg fsum product
    row_number rank dense_rank percent_rank cume_dist ntile lag lead first_value last_value nth_value columns
    and or xor not case if coalesce nullif ifnull greatest least cast try_cast
    round abs ceil floor sqrt pow power ln log exp sign mod trunc safe_divide int_div
    lower upper trim ltrim rtrim length substring substr left right concat concat_ws contains starts_with ends_with split_part str_position strpos initcap regexp_like regexp_extract regexp_matches
    year month day quarter week dayname monthname date_part date_diff datediff date_trunc timestamp_trunc datetime_trunc date_sub date_add strftime strptime time_to_str str_to_time str_to_date make_date
    date date_from_parts last_day last_day_of_month today current_date extract isodow day_of_week dayofweek day_of_week_iso dayofweek_iso day_of_month dayofmonth day_of_year dayofyear week_of_year weekofyear
    yearweek year_week ts_or_ds_to_date ts_or_ds_add epoch
""".split())
LONGEST = 20_000                                          # characters of one query
DEEPEST = 60                                              # joins, sub-queries and set operations of one query


class Blocked(ValueError):
    """The query broke a safety rule. It is refused, never repaired."""


class Invalid(ValueError):
    """The query is not usable SQL or names something that does not exist. The model may try again."""


def _is_inside(node: exp.Expression, ancestor: exp.Expression) -> bool:
    while node is not None and node is not ancestor:
        node = node.parent
    return node is ancestor


def _refers_to_cte(table: exp.Table) -> bool:
    """True only when a CTE of this name is visible where the table is used. A CTE declared elsewhere in the query must not
    excuse the name: the database would then look it up itself and could find one of its own catalog views."""
    name, node = table.name.lower(), table
    while node.parent is not None:
        parent = node.parent
        if isinstance(parent, exp.With):          # inside one CTE: it sees the earlier ones, and itself only when recursing
            at = next(i for i, cte in enumerate(parent.expressions) if cte is node)
            visible = list(parent.expressions[:at])
            if parent.args.get("recursive") and isinstance(node.this, exp.SetOperation) and _is_inside(table, node.this.expression):
                visible.append(node)
            if name in {cte.alias_or_name.lower() for cte in visible}:
                return True
            node = parent.parent                  # leave the whole WITH clause; its other names are not visible from here
            continue
        if isinstance(parent, exp.Query) and name in {cte.alias_or_name.lower() for cte in parent.ctes}:
            return True
        node = parent
    return False


def check(sql: str) -> str:
    """Return the query to run (with a row limit), or raise Blocked / Invalid."""
    if len(sql) > LONGEST:
        raise Blocked("The query is too long")
    try:
        statements = [s for s in sqlglot.parse(sql, read="duckdb") if s is not None]
    except (SqlglotError, RecursionError) as exc:
        raise Invalid(f"The SQL could not be parsed: {(str(exc).splitlines() or ['too deeply nested'])[0]}") from exc
    if len(statements) != 1:
        raise Blocked("Exactly one statement is allowed")
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.SetOperation)):
        raise Blocked("Only SELECT queries are allowed")
    if any(isinstance(node, WRITES) for node in tree.walk()):
        raise Blocked("The query tries to change data or settings")
    if any(isinstance(node, NOT_QUERIES) for node in tree.walk()):
        raise Blocked("Only plain SELECT queries are allowed")

    for table in tree.find_all(exp.Table):
        name, schema = table.name.lower(), table.db.lower()
        if not isinstance(table.this, exp.Identifier):
            raise Blocked("Table functions are not allowed")
        if not schema and _refers_to_cte(table):
            continue
        if table.catalog or schema != SCHEMA or name not in allowed_tables():
            if schema in ("", SCHEMA) and name.isidentifier() and not table.this.quoted:
                raise Invalid(f"Unknown table '{table.sql()}'. Use {SCHEMA}.<table> with one of: {', '.join(sorted(allowed_tables()))}")
            raise Blocked(f"Access to '{table.sql()}' is not allowed")

    for func in tree.find_all(exp.Func):
        fname = (func.name if isinstance(func, exp.Anonymous) else func.sql_name()).lower()
        if fname not in ALLOWED_FUNCTIONS:
            raise Blocked(f"The function '{fname}' is not on the list of allowed functions")
    if sum(isinstance(node, (exp.Join, exp.Subquery, exp.SetOperation, exp.CTE)) for node in tree.walk()) > DEEPEST:
        raise Blocked("The query has too many parts")

    pii = pii_columns()
    for node in tree.find_all(exp.Column, exp.Identifier):
        if node.name.lower() in pii:
            raise Blocked(f"'{node.name}' is personal data")
    return f"SELECT * FROM (\n{tree.sql(dialect='duckdb')}\n) AS answer LIMIT {ROW_LIMIT}"  # rebuilt from the checked tree  # nosec B608
