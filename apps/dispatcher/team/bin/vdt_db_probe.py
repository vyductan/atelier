#!/usr/bin/env python3
"""Read-only production Supabase inspection helper for the vyductan bot team.

Usage:
    python3 team/bin/vdt_db_probe.py migrations
    python3 team/bin/vdt_db_probe.py sql <read-only SQL via stdin or --query>

Guarantees:
- Never modifies schema or data. SQL runs inside `SET TRANSACTION READ ONLY`
  with a 15s statement timeout AND a lexical check rejecting non-read statements.
- Never prints SUPABASE_DB_PASSWORD or connection strings.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import quote

DB_REPO = Path.home() / "Developer" / "vyductan" / "database"
PSQL_CANDIDATES = (
    "/opt/homebrew/opt/postgresql@16/bin/psql",
    "/opt/homebrew/opt/libpq/bin/psql",
    "/usr/local/bin/psql",
    "psql",
)
PROBE_PATH = "/Users/vyductan/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
ALLOWED_START_RE = re.compile(r"^\s*(?:SELECT|WITH|EXPLAIN|SHOW|VALUES|TABLE)\b", re.IGNORECASE)
FORBIDDEN_SQL_RE = re.compile(
    r"\b(?:INSERT|UPDATE|DELETE|MERGE|UPSERT|DROP|ALTER|TRUNCATE|CREATE|GRANT|REVOKE|COPY|CALL|DO|SET|RESET|VACUUM|ANALYZE|REINDEX|LOCK|LISTEN|NOTIFY|PREPARE|EXECUTE|DEALLOCATE)\b",
    re.IGNORECASE,
)


def _strip_sql_noise(sql: str) -> str:
    """Strip single-quoted string literals and SQL comments before keyword checks."""
    out: list[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if ch == "-" and nxt == "-":
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            i += 2
            out.append(" ")
            continue
        if ch == "'":
            i += 1
            while i < n:
                if sql[i] == "'":
                    if i + 1 < n and sql[i + 1] == "'":
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append(" '' ")
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def validate_readonly_sql(raw_sql: str) -> str:
    sql = raw_sql.strip()
    if not sql:
        raise ValueError("empty SQL query")
    if len(sql) > 8000:
        raise ValueError("SQL query too long (max 8000 chars)")
    cleaned = _strip_sql_noise(sql).strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()
        sql = sql[:-1].rstrip() if sql.rstrip().endswith(";") else sql
    if ";" in cleaned:
        raise ValueError("multiple SQL statements (;) are not allowed")
    if not ALLOWED_START_RE.match(cleaned):
        raise ValueError("only read-only statements (SELECT/WITH/EXPLAIN/SHOW/VALUES/TABLE) are allowed")
    bad = FORBIDDEN_SQL_RE.search(cleaned)
    if bad:
        raise ValueError(f"forbidden SQL keyword in read-only probe: {bad.group(0).upper()}")
    return sql


def _read_db_url(db_repo: Path) -> str:
    env_file = db_repo / ".env"
    if not env_file.is_file():
        raise RuntimeError(f"missing {env_file}")
    password = ""
    for line in env_file.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*SUPABASE_DB_PASSWORD\s*=\s*(.*)$", line)
        if m:
            password = m.group(1).strip().strip('"').strip("'")
            break
    if not password:
        raise RuntimeError("SUPABASE_DB_PASSWORD is not set in database/.env")

    temp_dir = db_repo / "supabase" / ".temp"
    pooler_file = temp_dir / "pooler-url"
    encoded = quote(password, safe="")
    if pooler_file.is_file():
        pooler = pooler_file.read_text(encoding="utf-8").strip()
        if "://" in pooler and "@" in pooler:
            scheme, rest = pooler.split("://", 1)
            user_info, host_part = rest.split("@", 1)
            user = user_info.split(":", 1)[0]
            return f"{scheme}://{user}:{encoded}@{host_part}"
    ref = (temp_dir / "project-ref").read_text(encoding="utf-8").strip()
    return f"postgresql://postgres:{encoded}@db.{ref}.supabase.co:5432/postgres"


def _find_psql() -> str:
    for cand in PSQL_CANDIDATES:
        if cand == "psql" or os.path.exists(cand):
            return cand
    raise RuntimeError("psql not found")


def run_migrations(db_repo: Path = DB_REPO) -> int:
    env = dict(os.environ, CI="1", PATH=PROBE_PATH)
    res = subprocess.run(
        ["pnpm", "supabase:migration:list"],
        cwd=str(db_repo),
        env=env,
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )
    if res.stdout:
        print(res.stdout, end="")
    if res.stderr:
        print(res.stderr, end="", file=sys.stderr)
    return res.returncode


def run_readonly_sql(raw_sql: str, db_repo: Path = DB_REPO) -> int:
    sql = validate_readonly_sql(raw_sql)
    db_url = _read_db_url(db_repo)
    psql = _find_psql()
    wrapped = f"BEGIN READ ONLY;\nSET LOCAL statement_timeout = '15s';\n{sql};\nROLLBACK;\n"
    env = dict(os.environ, PATH=PROBE_PATH, PGSSLMODE="require")
    res = subprocess.run(
        [psql, db_url, "-v", "ON_ERROR_STOP=1", "--pset=pager=off"],
        input=wrapped,
        text=True,
        capture_output=True,
        env=env,
        timeout=30,
        check=False,
    )
    if res.stdout:
        print(res.stdout, end="")
    if res.stderr:
        safe_err = res.stderr.replace(db_url, "<redacted-db-url>")
        print(safe_err, end="", file=sys.stderr)
    return res.returncode


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only Supabase production probe")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrations")
    p_sql = sub.add_parser("sql")
    p_sql.add_argument("--query", default=None)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "migrations":
            return run_migrations()
        if args.cmd == "sql":
            raw = args.query if args.query is not None else sys.stdin.read()
            return run_readonly_sql(raw)
    except Exception as exc:  # noqa: BLE001
        print(f"STOP: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
