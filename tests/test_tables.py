"""Every table a module defines must exist after DB.create_all() on a brand-new database.

Dec 18: crdrop.py added the cr_drops table but create_all didn't import crdrop, so on Render the table was
never made and every dashboard, car and to-do page that asks for CR drops answered 500. In the other tests
the module is already imported by the time create_all runs, which hides this, so this test uses a fresh
Python process.
"""
from __future__ import annotations

import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SCRIPT = r"""
import importlib, pkgutil, sys
from sqlalchemy import inspect
import jimmy
from jimmy.db import DB, metadata
db = DB(sys.argv[1])
db.create_all()
have = set(inspect(db.engine).get_table_names())
for m in pkgutil.iter_modules(jimmy.__path__):
    try:
        importlib.import_module("jimmy." + m.name)
    except Exception:
        pass
missing = sorted(t.name for t in metadata.sorted_tables if t.name not in have)
print("MISSING=" + ",".join(missing))
"""


def test_create_all_makes_every_table(tmp_path):
    url = f"sqlite:///{tmp_path / 'fresh.db'}"
    env = {**os.environ, "PYTHONPATH": ROOT}
    out = subprocess.run([sys.executable, "-c", SCRIPT, url], cwd=str(tmp_path), env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    line = [x for x in out.stdout.splitlines() if x.startswith("MISSING=")]
    assert line, out.stdout + out.stderr
    missing = line[-1][len("MISSING="):]
    assert missing == "", f"create_all doesn't make these tables (add their module to DB.create_all): {missing}"
