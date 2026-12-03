"""Backend-independent transaction engine. No real service writer is enabled."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Change:
    key: str
    value: str

class TransactionError(RuntimeError):
    def __init__(self, cause, rollback_errors):
        self.rollback_errors = tuple(rollback_errors)
        super().__init__(str(cause) + ("; rollback: " + "; ".join(self.rollback_errors) if self.rollback_errors else "; rollback verified"))

def apply(changes, backend):
    """Backend must provide read(key) and write(key, value).
    Caller must validate the entire plan and hold an exclusive lock.
    Backend writes must be synchronous. This is not a crash recovery journal.
    """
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
        for key in attempted:
            try:
                if backend.read(key) != before[key]:
                    errors.append(key + ": restoration not verified")
            except Exception as rollback:
                errors.append(key + ": " + str(rollback))
        raise TransactionError(exc, errors) from exc
    return before

class MemoryBackend:
    """Simulation only; used for tests and never invokes system commands."""
    def __init__(self, state):
        self.state = dict(state)

    def read(self, key):
        return self.state[key]

    def write(self, key, value):
        self.state[key] = value
