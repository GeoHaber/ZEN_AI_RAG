"""The Data Analyst agent runs model-written pandas code; it must not run anything else.

2026-11-12: the only guard was a regex blocklist, which ``df.__class__.__mro__`` or
``getattr(...)`` walk around. ``execute_safely`` now also checks the AST and runs with
a restricted ``__builtins__``.
"""

import pytest

pd = pytest.importorskip("pandas")

from Core.data_analyst_agent import DataAnalystAgent, _sandbox_violation  # noqa: E402


@pytest.fixture
def df():
    return pd.DataFrame({"region": ["a", "b", "a"], "sales": [1.0, 2.0, 3.0]})


@pytest.mark.parametrize(
    "code",
    [
        "result = df.groupby('region')['sales'].sum()",
        "result = df.describe(include='all').T[['count','mean','min','max']].dropna(how='all')",
        "result = df[df['sales'] > 1].apply(lambda r: r['sales'] * 2, axis=1).sum()",
        "result = sorted(zip(df['region'], df['sales']))",
    ],
)
def test_ordinary_pandas_code_runs(df, code):
    result, error = DataAnalystAgent().execute_safely(code, df)
    assert error is None, error
    assert result is not None


@pytest.mark.parametrize(
    "code",
    [
        "result = df.__class__.__mro__[-1].__subclasses__()",  # classic sandbox escape
        "result = getattr(df, 'to_csv')('x.csv')",
        "result = df.to_pickle('x.pkl')",
        "result = pd.read_csv('C:/Windows/win.ini')",
        "result = df.eval('sales * 2')",
        "result = __builtins__",
        "result = type(df)",
        "result = (lambda: 0).__globals__",
    ],
)
def test_escape_attempts_are_refused(df, code):
    assert _sandbox_violation(code) is not None
    result, error = DataAnalystAgent().execute_safely(code, df)
    assert result is None and error


def test_builtins_are_restricted(df):
    """Even code the checks allow sees only the safe builtins (no open, no __import__)."""
    result, error = DataAnalystAgent().execute_safely("result = len(df)", df)
    assert error is None and result == 3
    _, error = DataAnalystAgent().execute_safely("result = print('x')", df)
    assert error and "NameError" in error
