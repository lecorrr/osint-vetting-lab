"""The premises of the exceptions the dependency audit makes (the audit step in
.github/workflows/ci.yml). An exception is only as good as the reason it rests on, so the
reason is tested here on every run."""

import subprocess
import sys

IMPORT_EVERYTHING = """
import importlib, pkgutil, sys
import vetlab
for module in pkgutil.walk_packages(vetlab.__path__, "vetlab."):
    if not module.name.startswith("vetlab.db.migrations"):  # Alembic runs those itself
        importlib.import_module(module.name)
print(sorted(name for name in sys.modules if name.startswith("PIL.ImageMath")))
"""


def test_nothing_in_the_program_loads_pillows_imagemath() -> None:
    # CVE-2026-137940 (GHSA-rr9w-vmjp-9cg9) is an integer overflow in ImageMath's integer
    # divide and modulo. Only ImageMath reaches that code, and no module of this program or
    # of what it imports loads ImageMath, so the audit ignores the advisory until Pillow
    # releases the fix.
    loaded = subprocess.run(
        [sys.executable, "-c", IMPORT_EVERYTHING],
        capture_output=True,
        text=True,
        check=True,
        timeout=180,
    )
    assert loaded.stdout.strip() == "[]"
