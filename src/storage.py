import json
import os
import tempfile
from pathlib import Path

import profile_password

PATH = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "linux-mint-xfce-profile-manager" / "profiles.json"
def load():
    if not PATH.exists():
        return {"profiles": {}, "theme": "system", "language": "pl"}
    data = json.loads(PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("profiles"), dict):
        raise ValueError("Invalid configuration")
    if profile_password.KEY in data and not profile_password.valid_verifier(data[profile_password.KEY]):
        raise ValueError("Nieprawidłowy zapis hasła profili / Invalid profile password record")
    for name, p in data["profiles"].items():
        if not isinstance(name, str) or not isinstance(p, dict) or p.get("power") not in ("performance", "balanced", "power-saver") or not isinstance(p.get("services"), dict) or any(type(v) is not bool for v in p["services"].values()):
            raise ValueError("Invalid profile: " + str(name))
    return data
def save(data):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=PATH.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, PATH)
    finally:
        if os.path.exists(name):
            os.unlink(name)
