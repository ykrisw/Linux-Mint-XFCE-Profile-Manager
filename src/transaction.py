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
    changes = tuple(changes)
    if len({c.key for c in changes}) != len(changes):
        raise ValueError("Duplicate transaction key")
    before = {c.key: backend.read(c.key) for c in changes}
    attempted = []
    reconciles = getattr(backend, "reconciles_service_state", lambda _key: False)
    read_stable = getattr(backend, "read_stable", backend.read)
    try:
        for c in changes:
            reconciles_state = reconciles(c.key)
            current = (read_stable if reconciles_state else backend.read)(c.key)
            if current != before[c.key]:
                if not reconciles_state or current != c.value:
                    raise RuntimeError("State changed before operation: " + c.key)
                if attempted:
                    attempted.append(c.key)
                continue
            if current == c.value:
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
                if read_stable(key) != before[key]:
                    backend.write(key, before[key])
            except Exception as rollback:
                errors.append(key + ": " + str(rollback))
        for key in before:
            try:
                if read_stable(key) != before[key]:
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
