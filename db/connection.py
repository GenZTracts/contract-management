"""SQL Server connection. The connection string comes from the environment only."""

import os

import pyodbc
from dotenv import load_dotenv

load_dotenv()


def get_connection() -> pyodbc.Connection:
    conn_str = os.environ.get("DB_CONNECTION_STRING")
    if not conn_str:
        raise RuntimeError("DB_CONNECTION_STRING is not set. See .env.example.")
    return pyodbc.connect(conn_str, timeout=5)
