"""No code uses a name that was never defined. Dec 26: reading a payment paper said "name 'PAYMENTS_SCHEMA' is not defined" on the live
app; the tests use a stand-in for Claude, so none of them had run that line."""
import pathlib

from pyflakes import checker, messages

ROOT = pathlib.Path(__file__).resolve().parent.parent / "jimmy"


def test_every_name_is_defined():
    import ast
    bad = []
    for f in sorted(ROOT.rglob("*.py")):
        for m in checker.Checker(ast.parse(f.read_text()), str(f)).messages:
            if isinstance(m, messages.UndefinedName):
                bad.append(f"{f.name}:{m.lineno} {m.message_args[0]}")
    assert not bad, bad
