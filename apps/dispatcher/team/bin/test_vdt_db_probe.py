"""Unit tests for team/bin/vdt_db_probe.py read-only SQL guardrails."""
from __future__ import annotations

import pytest

import vdt_db_probe as P


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1",
        "select id, title from public.tasks limit 5;",
        "WITH c AS (SELECT 1 AS x) SELECT * FROM c",
        "EXPLAIN SELECT * FROM english.word_meanings LIMIT 1",
        "SHOW search_path",
        "SELECT 'DROP TABLE foo; DELETE FROM bar' AS note -- UPDATE comment",
        "/* ALTER TABLE */ SELECT count(*) FROM english.word_meanings",
    ],
)
def test_allows_readonly_sql(sql: str) -> None:
    assert P.validate_readonly_sql(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "",
        "INSERT INTO public.tasks VALUES (1)",
        "UPDATE public.tasks SET title = 'x'",
        "DELETE FROM public.tasks WHERE id = '1'",
        "DROP TABLE public.tasks",
        "ALTER TABLE english.word_meanings ADD COLUMN x text",
        "TRUNCATE english.word_meanings",
        "CREATE TABLE public.x (id int)",
        "WITH d AS (DELETE FROM public.tasks RETURNING *) SELECT * FROM d",
        "SELECT 1; DROP TABLE public.tasks",
        "GRANT ALL ON TABLE public.tasks TO anon",
    ],
)
def test_rejects_mutating_or_chained_sql(sql: str) -> None:
    with pytest.raises(ValueError):
        P.validate_readonly_sql(sql)
