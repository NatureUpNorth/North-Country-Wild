import boto3
import functools
import json
from io import StringIO
import os
import random
import re
import string
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

import pandas as pd
from psycopg2.errors import OperationalError, ReadOnlySqlTransaction
from psycopg2.extensions import connection
from psycopg2.extras import DictCursor, NamedTupleCursor
from psycopg2.pool import SimpleConnectionPool

_POOL: Dict[str, Any] = {}
_PID = os.getpid()
_REGION_NAME = "us-east-1"
_PARAMETER_NAME = (
    "arn:aws:ssm:us-east-1:502732585705:parameter/north_country_wild_2026_credentials"
)


def return_connection(environment: str, connection: connection) -> None:
    pool = _POOL[environment]
    pool.putconn(connection)


def get_dsn(config: Dict[str, str]) -> str:
    return "user='{user}' password='{password}' dbname='{dbname}' host='{host}'".format(
        **config
    )


# _POOL is just a dictionary with environment as the key and the SimpleConnectionPool
# as the value
def _get_connection_from_config(environment: str, config: Dict[str, str]) -> connection:
    global _PID, _POOL
    if _PID != os.getpid():
        # multi-processing, we need to flush the pools
        _POOL = {}
        _PID = os.getpid()
    try:
        return _POOL.setdefault(
            environment, SimpleConnectionPool(1, 20, get_dsn(config))
        ).getconn()
    except OperationalError as e:
        print(f"OperationalError occured while getting connection pool. {e}")
        time.sleep(10)
        if _PID != os.getpid():
            # re-flush the pool in case of multiprocessing
            _POOL = {}
            _PID = os.getpid()
        return _POOL.setdefault(
            environment, SimpleConnectionPool(1, 20, get_dsn(config))
        ).getconn()


def get_connection(environment: str) -> connection:
    parameter_json = boto3.client(
        "ssm", region_name=_REGION_NAME, endpoint_url=None
    ).get_parameter(Name=_PARAMETER_NAME)["Parameter"]["Value"]
    config = json.loads(parameter_json)
    return _get_connection_from_config(environment, config)


def execute(
    ENVIRONMENT: str,
    sql: str,
    substitutions: Optional[Union[Sequence, Mapping]] = None,
    connection: Optional[connection] = None,
) -> None:
    """
    For SQL statements with no return value, like INSERT
    """
    local_connection = get_connection(ENVIRONMENT) if connection is None else connection
    cursor = local_connection.cursor()
    cursor.execute(sql, substitutions)
    cursor.close()
    local_connection.commit()
    if local_connection != connection:
        return_connection(ENVIRONMENT, local_connection)


def run_query(
    ENVIRONMENT: str,
    sql: str,
    substitutions: Optional[Union[Sequence, Mapping]] = None,
    as_dictionary: bool = False,
    connection: Optional[connection] = None,
    read_only: bool = False,
) -> List[Any]:
    """
    Returns results as a list of named tuples using the column names, eg
    [Record(id=2, request_id='44b4b11e-8e5b-11e7-ac3a-0b3b907cea19', lifecycle_hook_name=None, acknowledged_at=None)]
    or dictionaries if as_dictionary is True
    """
    cursor_factory = DictCursor if as_dictionary else NamedTupleCursor
    real_connection = get_connection(ENVIRONMENT) if connection is None else connection
    if read_only:
        real_connection.set_session(readonly=True)
    cursor = real_connection.cursor(cursor_factory=cursor_factory)
    try:
        cursor.execute(sql, substitutions)
    except ReadOnlySqlTransaction as e:
        # Important to close the cursor/end any transaction before re-raising the error
        # Otherwise later update/deletes etc. can run into issues due to locked data.
        cursor.close()
        real_connection.close()
        raise (e)
    except OperationalError as e:
        print("nope")
        raise (e)
    rows = cursor.fetchall()
    cursor.close()
    real_connection.commit()
    if connection is None:
        return_connection(ENVIRONMENT, real_connection)
    return rows


def get_list(
    ENVIRONMENT: str,
    sql: str,
    substitutions: Optional[Union[Sequence, Mapping]] = None,
    connection: Optional[connection] = None,
) -> List[Any]:
    rows = run_query(
        ENVIRONMENT=ENVIRONMENT,
        sql=sql,
        substitutions=substitutions,
        connection=connection,
    )
    return [row[0] for row in rows]


def _validate_col_names(df: pd.DataFrame, table_name: str) -> None:
    environment = "north_country_wild"
    table_columns = get_list(
        environment,
        f"SELECT column_name FROM information_schema.columns where table_name = '{table_name}';",
    )
    # Column names in Postgresql are case-insensitive unless surrounded by quotes. Default to all-lowercase
    # The dataframe may hold a subset of the table's columns (inserts/upserts name their
    # columns explicitly); omitted columns get their default / are left unchanged on update.
    if not table_columns:
        raise Exception(f"Table {table_name} not found")
    unknown = set(df.columns.str.lower()) - set(table_columns)
    if unknown:
        raise Exception(f"Columns {sorted(unknown)} in dataframe are not in table {table_name}")


def _make_temp_table_name():
    random_str = "".join([random.choice(string.ascii_lowercase) for i in range(10)])
    return f"temp_bulk_upload_{random_str}"


def _create_upsert_conflict_statement(
    pkeys: List[str], columns: List[str], do_nothing_on_conflict: bool = False
) -> str:
    """
    ON CONFLICT (pkeys)
    DO UPDATE SET
        col1 = EXCLUDED.col1,
        col2 = EXCLUDED.col2,
        ...
    or ON CONFLICT (pkeys) DO NOTHING (insert new rows only, leave existing ones alone)
    """
    conflict_str = ", ".join(_quote(col) for col in pkeys)
    set_columns = ", ".join(
        [f"{_quote(col)} = EXCLUDED.{_quote(col)}" for col in columns if col not in pkeys]
    )
    if do_nothing_on_conflict or not set_columns:
        return f"ON CONFLICT ({conflict_str}) DO NOTHING"
    return f"ON CONFLICT ({conflict_str}) DO UPDATE SET {set_columns}"


def _quote(column: str) -> str:
    validate_table_name(column)
    return f'"{column.lower()}"'


def _create_upsert_statement(
    table_name: str,
    temp_table_name: str,
    pkeys: List[str],
    columns: List[str],
    do_nothing_on_conflict: bool = False,
) -> str:
    # Name columns explicitly so dataframe column order doesn't have to match the table
    column_list = ", ".join(_quote(col) for col in columns)
    insert = f"INSERT INTO {table_name} ({column_list}) SELECT {column_list} FROM {temp_table_name}"
    conflict_statement = _create_upsert_conflict_statement(
        pkeys, columns, do_nothing_on_conflict
    )
    return f"{insert} {conflict_statement}"


def _bulk_insert_df_with_conn(
    df: pd.DataFrame, table_name: str, conn: connection, use_custom_na_rep: bool = False
) -> None:
    # http://initd.org/psycopg/docs/usage.html#copy
    # Use CSV format (not copy_from's text format) so quoted values containing
    # commas, e.g. "name1, name2" or free-text notes, aren't split into columns
    validate_table_name(table_name)
    null_marker = "\\N" if use_custom_na_rep else ""
    filelike = StringIO()
    df.to_csv(filelike, index=False, header=False, na_rep=null_marker)

    cursor = conn.cursor()
    try:
        filelike.seek(0)
        column_list = ", ".join(_quote(col) for col in df.columns)
        cursor.copy_expert(
            f"COPY {table_name} ({column_list}) FROM STDIN WITH (FORMAT csv, NULL '{null_marker}')",
            filelike,
        )
        conn.commit()
    finally:
        cursor.close()


def upsert_from_df(
    df: pd.DataFrame,
    table_name: str,
    pkeys: List[str],
    use_custom_na_rep: bool = False,
    do_nothing_on_conflict: bool = False,
):
    """
    Upsert df into table_name. With do_nothing_on_conflict=True, only rows with new
    primary keys are inserted and existing rows are left untouched.
    """
    validate_table_name(table_name)
    _validate_col_names(df, table_name)

    env = "north_country_wild"
    connection = get_connection(env)

    temp_table_name = _make_temp_table_name()
    upsert_statement = _create_upsert_statement(
        table_name, temp_table_name, pkeys, list(df.columns), do_nothing_on_conflict
    )

    exc = functools.partial(execute, env, connection=connection)

    try:
        exc(f"DROP TABLE IF EXISTS {temp_table_name}")
        exc(f"CREATE TEMPORARY TABLE {temp_table_name} (LIKE {table_name} INCLUDING DEFAULTS);")
        _bulk_insert_df_with_conn(df, temp_table_name, connection, use_custom_na_rep)
        exc(upsert_statement)
    finally:
        return_connection(env, connection)


def validate_table_name(table_name):
    # We're open to SQL injection in some places where we string-template queries :(
    if not re.match(r"^[\w]+$", table_name):
        raise RuntimeError(f"Nice try; {table_name} not a safe SQL table name")


def bulk_insert_with_copy_expert(df, table_name):
    validate_table_name(table_name)

    environment = "north_country_wild"
    filelike = StringIO()
    df.to_csv(filelike, index=False, header=False)

    conn = get_connection(environment)
    cursor = conn.cursor()
    try:
        filelike.seek(0)
        cursor.copy_expert(f"COPY {table_name} FROM stdin (format csv)", filelike)
        conn.commit()
    finally:
        cursor.close()
    return_connection(environment, conn)
