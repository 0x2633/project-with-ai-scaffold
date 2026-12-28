"""Import first: puts the template's scripts on the path the way they run in a project."""

from pathlib import Path
import sys

SCAFFOLD = Path(__file__).resolve().parent.parent
TEMPLATE = SCAFFOLD / "template"
SCRIPTS = TEMPLATE / "scripts"
for folder in (SCRIPTS, TEMPLATE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
sys.dont_write_bytecode = True
