from dataclasses import dataclass
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
@dataclass(frozen=True)
class Change:
    key: str
    value: str
class TransactionError(RuntimeError):
    def __init__(self, cause, rollback_errors):
        self.rollback_errors = tuple(rollback_errors)
        super().__init__(str(cause) + ("; rollback: " + "; ".join(self.rollback_errors) if self.rollback_errors else "; rollback verified"))
@contextmanager
def activation_lock():
    directory = Path(os.environ.get("XDG_RUNTIME_DIR") or Path.home()/".local/state/linux-mint-xfce-profile-manager")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(directory/"linux-mint-xfce-profile-manager.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another activation is running") from exc
        yield
    finally:
        os.close(fd)
def apply(changes, backend):
    changes = tuple(changes)
    if len({c.key for c in changes}) != len(changes):
        raise ValueError("Duplicate transaction key")
    before = {c.key: backend.read(c.key) for c in changes}
    attempted = []
    try:
        for c in changes:
            if backend.read(c.key) != before[c.key]:
                raise RuntimeError("State changed before operation: " + c.key)
            if before[c.key] == c.value:
                continue
            attempted.append(c.key)
            backend.write(c.key, c.value)
            if backend.read(c.key) != c.value:
                raise RuntimeError("Verification failed: " + c.key)
        for c in changes:
            if backend.read(c.key) != c.value:
                raise RuntimeError("Final verification failed: " + c.key)
    except Exception as exc:
        errors = []
        for key in reversed(attempted):
            try:
                if backend.read(key) != before[key]:
                    backend.write(key, before[key])
            except Exception as rollback:
                errors.append(key + ": " + str(rollback))
        for key in before:
            try:
                if backend.read(key) != before[key]:
                    errors.append(key + ": restoration not verified")
            except Exception as rollback:
                errors.append(key + ": " + str(rollback))
        raise TransactionError(exc, errors) from exc
    return before
class MemoryBackend:
    def __init__(self, state):
        self.state = dict(state)
    def read(self, key):
        return self.state[key]
    def write(self, key, value):
        self.state[key] = value
