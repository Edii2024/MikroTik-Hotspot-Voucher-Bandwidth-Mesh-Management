"""RouterOS API access layer.

Two drivers share one tiny interface:
  * LiveRouterAPI  - real MikroTik over the binary API (8728, or 8729 with SSL),
                     works with RouterOS v6 and v7 via `librouteros`.
  * MockRouterAPI  - in-memory RouterOS simulator, used for demos and tests
                     (MV_ROUTER_DRIVER=mock).

Paths are written RouterOS style: "/ip/hotspot/user".
"""
from __future__ import annotations

import itertools
import re
import ssl
import threading
from contextlib import contextmanager
from typing import Any, Iterator

from app.config import get_config
from app.models import Router
from app.security import decrypt_secret


class RouterError(Exception):
    pass


_DUR_RE = re.compile(r"(\d+)(w|d|h|ms|m|s)")
_DUR_MULT = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1, "ms": 0}


def parse_duration(value: Any) -> int:
    """'1w2d3h4m5s' / '01:02:03' / int -> seconds."""
    if value is None or value == "":
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value)
    if ":" in s:  # hh:mm:ss
        parts = [int(p) for p in s.split(":")]
        while len(parts) < 3:
            parts.insert(0, 0)
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    return sum(int(n) * _DUR_MULT[u] for n, u in _DUR_RE.findall(s))


class BaseRouterAPI:
    def list(self, path: str, **filters) -> list[dict]:
        raise NotImplementedError

    def add(self, path: str, **data) -> str:
        raise NotImplementedError

    def update(self, path: str, item_id: str, **data) -> None:
        raise NotImplementedError

    def remove(self, path: str, item_id: str) -> None:
        raise NotImplementedError

    def command(self, path: str, **data) -> list[dict]:
        """Run an action or set a single-item menu, e.g. "/system/backup/save", "/ip/dns/set"."""
        raise NotImplementedError

    def close(self) -> None:
        pass

    # helpers -------------------------------------------------------
    def find_one(self, path: str, **filters) -> dict | None:
        rows = self.list(path, **filters)
        return rows[0] if rows else None

    def upsert(self, path: str, match: dict, data: dict) -> str:
        """Create or update the item matching `match` (e.g. {"name": "x"})."""
        row = self.find_one(path, **match)
        if row:
            self.update(path, row[".id"], **data)
            return row[".id"]
        return self.add(path, **{**match, **data})

    def remove_where(self, path: str, **filters) -> int:
        rows = self.list(path, **filters)
        for r in rows:
            self.remove(path, r[".id"])
        return len(rows)


def _matches(row: dict, filters: dict) -> bool:
    return all(str(row.get(k, "")) == str(v) for k, v in filters.items())


class LiveRouterAPI(BaseRouterAPI):
    def __init__(self, host: str, port: int, username: str, password: str, use_ssl: bool, timeout: int):
        from librouteros import connect
        kwargs: dict[str, Any] = dict(host=host, port=port, username=username, password=password, timeout=timeout)
        if use_ssl:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE  # RouterOS ships self-signed certs
            kwargs["ssl_wrapper"] = ctx.wrap_socket
        try:
            self._api = connect(**kwargs)
        except Exception as e:  # socket errors, login failures
            raise RouterError(f"Cannot connect to {host}:{port} - {e}") from e

    def _path(self, path: str):
        return self._api.path(*[p for p in path.split("/") if p])

    @staticmethod
    def _clean(data: dict) -> dict:
        out = {}
        for k, v in data.items():
            if isinstance(v, bool):
                v = "yes" if v else "no"
            out[k] = v
        return out

    def list(self, path: str, **filters) -> list[dict]:
        try:
            rows = [dict(r) for r in self._path(path)]
        except Exception as e:
            raise RouterError(f"list {path}: {e}") from e
        return [r for r in rows if _matches(r, filters)] if filters else rows

    def add(self, path: str, **data) -> str:
        try:
            return self._path(path).add(**self._clean(data))
        except Exception as e:
            raise RouterError(f"add {path}: {e}") from e

    def update(self, path: str, item_id: str, **data) -> None:
        try:
            self._path(path).update(**{".id": item_id, **self._clean(data)})
        except Exception as e:
            raise RouterError(f"update {path}: {e}") from e

    def remove(self, path: str, item_id: str) -> None:
        try:
            self._path(path).remove(item_id)
        except Exception as e:
            raise RouterError(f"remove {path}: {e}") from e

    def command(self, path: str, **data) -> list[dict]:
        try:
            return [dict(r) for r in self._api(path, **self._clean(data))]
        except Exception as e:
            raise RouterError(f"{path}: {e}") from e

    def close(self) -> None:
        try:
            self._api.close()
        except Exception:
            pass


class MockRouterAPI(BaseRouterAPI):
    """Thread-safe in-memory RouterOS. State is shared per host across connections."""
    _stores: dict[str, dict[str, list[dict]]] = {}
    _lock = threading.Lock()
    _ids = itertools.count(1)

    def __init__(self, host: str, **_):
        with self._lock:
            if host not in self._stores:
                self._stores[host] = {
                    "/system/resource": [{".id": "*0", "board-name": "hAP ax3 (mock)", "version": "7.16 (stable)",
                                          "cpu-load": 7, "uptime": "3d4h12m", "free-memory": 734003200,
                                          "total-memory": 1073741824}],
                    "/system/identity": [{".id": "*0", "name": f"mock-{host}"}],
                }
        self.store = self._stores[host]
        self.host = host

    @classmethod
    def reset(cls):
        with cls._lock:
            cls._stores.clear()

    def list(self, path: str, **filters) -> list[dict]:
        with self._lock:
            rows = [dict(r) for r in self.store.get(path, [])]
        return [r for r in rows if _matches(r, filters)]

    def add(self, path: str, **data) -> str:
        with self._lock:
            rows = self.store.setdefault(path, [])
            if "name" in data and any(r.get("name") == data["name"] for r in rows):
                raise RouterError(f"add {path}: failure: already have such name")
            before = data.pop("place-before", None)
            item_id = f"*{next(self._ids):X}"
            row = {".id": item_id, **{k: v for k, v in data.items()}}
            idx = next((i for i, r in enumerate(rows) if r[".id"] == before), None)
            rows.insert(idx, row) if idx is not None else rows.append(row)
            return item_id

    def update(self, path: str, item_id: str, **data) -> None:
        with self._lock:
            for r in self.store.get(path, []):
                if r[".id"] == item_id:
                    r.update(data)
                    return
        raise RouterError(f"update {path}: no such item {item_id}")

    def remove(self, path: str, item_id: str) -> None:
        with self._lock:
            rows = self.store.get(path, [])
            self.store[path] = [r for r in rows if r[".id"] != item_id]

    def command(self, path: str, **data) -> list[dict]:
        menu, action = path.rsplit("/", 1)
        with self._lock:
            rows = self.store.setdefault(menu, [])
            if action == "set":  # single-item menu
                if not rows:
                    rows.append({".id": "*0"})
                rows[0].update(data)
            elif action == "make-static":
                next(r for r in rows if r[".id"] == data[".id"])["dynamic"] = "false"
            else:
                self.store.setdefault("commands", []).append({"path": path, **data})
        return []

    # simulation helpers (tests / demo) ---------------------------
    def simulate_login(self, username: str, mac: str, ip: str, uptime: str = "5m",
                       bytes_in: int = 1000, bytes_out: int = 5000) -> None:
        self.add("/ip/hotspot/active", user=username, **{"mac-address": mac, "address": ip, "uptime": uptime,
                                                        "bytes-in": bytes_in, "bytes-out": bytes_out})
        user = self.find_one("/ip/hotspot/user", name=username)
        if user:
            self.update("/ip/hotspot/user", user[".id"], uptime=uptime, **{"bytes-in": bytes_in, "bytes-out": bytes_out})


def _password(router: Router) -> str:
    try:
        return decrypt_secret(router.password_enc)
    except Exception:
        raise RouterError(PASSWORD_UNREADABLE)


# Shown when password_enc was made with another MV_SECRET_KEY: typically a backup restored from
# another server or the desktop app without a backup password.
PASSWORD_UNREADABLE = ("Router password can't be read on this server (it was saved with another secret key, "
                       "e.g. restored from another server's backup). Edit the router in Sites & Routers and "
                       "enter its password again.")


@contextmanager
def open_direct(host: str, port: int, username: str, password: str, use_ssl: bool = False,
                timeout: int = 8) -> Iterator[BaseRouterAPI]:
    """Connect with credentials that are not stored (router setup)."""
    if get_config().ROUTER_DRIVER == "mock":
        api: BaseRouterAPI = MockRouterAPI(host)
    else:
        api = LiveRouterAPI(host, port, username, password, use_ssl, timeout)
    try:
        yield api
    finally:
        api.close()


@contextmanager
def open_router(router: Router, timeout: int = 8) -> Iterator[BaseRouterAPI]:
    cfg = get_config()
    if cfg.ROUTER_DRIVER == "mock":
        api: BaseRouterAPI = MockRouterAPI(router.host)
    else:
        api = LiveRouterAPI(router.host, router.port, router.username, _password(router), router.use_ssl, timeout)
    try:
        yield api
    finally:
        api.close()
