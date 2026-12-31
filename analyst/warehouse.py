"""Run a query on a locked-down, read-only connection.

`run` is for the app's own queries. `run_apart` is for queries a model wrote: they run in a process of their own, which is ended when it
takes too long or too much memory. The database's own memory limit does not cover every value a query can build, so it is not enough."""
from __future__ import annotations

import json
import math
import os
import subprocess  # nosec B404 - starts this program itself, with the query as data
import sys
import threading
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import duckdb

from analyst.config import DB_PATH, ROOT, TIMEOUT_S


MAX_CELL = 2000        # characters kept from any one text value
MEMORY_MB = 600        # for one query of the model, everything included
AT_ONCE = threading.Semaphore(3)
TOO_MUCH_MEMORY, REFUSED = 77, 78


class QueryError(ValueError):
    """The database rejected the query or it ran too long."""


def connect(path=None) -> duckdb.DuckDBPyConnection:
    """Second line of defence behind the SQL checks: read-only, no files or network, and the settings cannot be changed."""
    path = path or DB_PATH
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing: run `make data` first")
    return duckdb.connect(str(path), read_only=True,
                          config={"enable_external_access": False, "memory_limit": "1GB", "threads": 2, "max_temp_directory_size": "0KB",
                                  "autoinstall_known_extensions": False, "autoload_known_extensions": False, "lock_configuration": True})


def _clean(value):
    """Values the screen and the API can always carry: text is cut off, lists and other nested values become cut-off text, and
    infinity or not-a-number become empty."""
    if isinstance(value, str):
        return value[:MAX_CELL]
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (list, tuple, dict, set, bytes, bytearray)):
        return str(value)[:MAX_CELL]
    return value


def run(sql: str, path=None, timeout_s: float = TIMEOUT_S) -> tuple[list[str], list[tuple]]:
    con = connect(path)
    timer = threading.Timer(timeout_s, con.interrupt)
    try:
        timer.start()
        cursor = con.execute(sql)
        columns = [d[0] for d in cursor.description]
        return columns, [tuple(_clean(v) for v in row) for row in cursor.fetchall()]
    except duckdb.InterruptException as exc:
        raise QueryError(f"The query ran longer than {timeout_s:.0f} seconds") from exc
    except duckdb.Error as exc:
        raise QueryError(str(exc).split("\n\n")[0][:500]) from exc
    finally:
        timer.cancel()
        con.close()


# ---------- a process of its own ----------

def _pack(v):
    """Values JSON does not know keep their kind."""
    if isinstance(v, datetime):
        return {"t": v.isoformat()}
    if isinstance(v, date):
        return {"d": v.isoformat()}
    if isinstance(v, Decimal):
        return {"n": str(v)}
    return v if v is None or isinstance(v, (bool, int, float, str)) else str(v)[:MAX_CELL]


def _unpack(v):
    if not isinstance(v, dict):
        return v
    (kind, text), = v.items()
    return {"t": datetime.fromisoformat, "d": date.fromisoformat, "n": Decimal}[kind](text)


def run_apart(sql: str, path=None, timeout_s: float = TIMEOUT_S, memory_mb: int = MEMORY_MB) -> tuple[list[str], list[tuple]]:
    path = Path(path or DB_PATH)
    if not path.exists():
        raise FileNotFoundError(f"{path} is missing: run `make data` first")
    keep = {k: os.environ[k] for k in ("PATH", "LANG", "TMPDIR", "SYSTEMROOT") if k in os.environ}          # no key and no token
    order = json.dumps({"sql": sql, "path": str(path.resolve()), "timeout": timeout_s, "memory": memory_mb})
    with AT_ONCE:
        try:
            done = subprocess.run([sys.executable, "-m", "analyst.warehouse"], input=order, capture_output=True, text=True, encoding="utf-8", timeout=timeout_s + 3, cwd=ROOT, env=keep)  # nosec B603
        except subprocess.TimeoutExpired as exc:
            raise QueryError(f"The query ran longer than {timeout_s:.0f} seconds") from exc
    if done.returncode == REFUSED:
        raise QueryError(done.stdout[:500])
    if done.returncode:                                    # also when the system itself ended the process
        raise QueryError("The query needs too much memory" if done.returncode in (TOO_MUCH_MEMORY, -9, 137) else "The query could not be run")
    found = json.loads(done.stdout)
    return found["columns"], [tuple(_unpack(v) for v in row) for row in found["rows"]]


def _watch(limit_mb: int) -> None:
    """Ends this process as soon as it has used more memory than allowed."""
    import resource
    import time
    unit = 1 if sys.platform == "darwin" else 1024          # macOS counts bytes, Linux counts kilobytes
    while resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit < limit_mb * 1024 * 1024:
        time.sleep(0.01)
    os._exit(TOO_MUCH_MEMORY)


def _apart() -> int:
    order = json.loads(sys.stdin.read())
    threading.Thread(target=_watch, args=(order["memory"],), daemon=True).start()
    try:
        columns, rows = run(order["sql"], Path(order["path"]), order["timeout"])
    except QueryError as exc:
        sys.stdout.write(str(exc))
        return REFUSED
    json.dump({"columns": columns, "rows": [[_pack(v) for v in row] for row in rows]}, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(_apart())
