import sys
import tempfile
from pathlib import Path
from typing import IO

if sys.platform == "win32":
    import msvcrt

    def lock_file(file: IO[str]) -> None:
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)

else:
    import fcntl

    def lock_file(file: IO[str]) -> None:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


LOCK_NAME = "OpenSkydive.lock"


class AlreadyRunning(RuntimeError):
    pass


def default_lock_path() -> Path:
    return Path(tempfile.gettempdir()) / LOCK_NAME


def hold_single_instance(path: Path) -> IO[str]:
    file = path.open("a")
    try:
        lock_file(file)
    except (BlockingIOError, PermissionError) as error:
        file.close()
        raise AlreadyRunning("OpenSkydive is already running.") from error
    return file
