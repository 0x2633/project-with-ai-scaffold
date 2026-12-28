"""Start git itself in the script tests, not Apple's stand-in for it.

On a Mac, /usr/bin/git looks up the developer tools at every start and then
starts the git that it found: about 14 ms a time instead of 5. The tests start
git many thousands of times, so importing this module puts a link to the
program itself first on PATH. On Linux, or when another git comes first on
PATH, it does nothing. Only for tests: the gates use the git that PATH gives.
"""

import atexit
import os
import shutil
import subprocess
import tempfile

STAND_IN = "/usr/bin/git"


def program():
    """The git behind the stand-in; None when there is nothing to replace."""
    if shutil.which("git") != STAND_IN:
        return None
    try:
        answer = subprocess.run(["xcrun", "-f", "git"], capture_output=True, text=True)
    except OSError:  # no xcrun: not a Mac
        return None
    path = answer.stdout.strip()
    found = answer.returncode == 0 and path != STAND_IN and os.access(path, os.X_OK)
    return path if found else None


def put_first_on_path():
    path = program()
    if path is None:
        return
    folder = tempfile.mkdtemp(prefix="direct-git-")
    atexit.register(shutil.rmtree, folder, ignore_errors=True)
    os.symlink(path, os.path.join(folder, "git"))
    os.environ["PATH"] = folder + os.pathsep + os.environ["PATH"]


put_first_on_path()
