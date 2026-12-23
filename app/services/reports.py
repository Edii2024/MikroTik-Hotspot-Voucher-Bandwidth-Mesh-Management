"""Reports: the permanent sales ledger, router health history, and the financial / network report maths.

Ledger
------
Expired vouchers are purged after `voucher_delete_after_expiry_days`, so reports cannot be built on
the vouchers table. Every activation is copied into SaleRecord (price, plan, site, seller, commission)
and its usage is kept up to date while the voucher lives. backfill_ledger() fills it from existing
vouchers once, at start-up.

Bandwidth history
-----------------
The ledger only holds each voucher's lifetime counters, which would put all of a 30-day voucher's
traffic on its first day. Each time sync_ledger() sees the counters grow it adds the growth to a
UsageRecord for that voucher and the current hour, so bandwidth reports count data when it was used.

Health history
--------------
The enforcement loop already talks to every hotspot router; record_sample() stores one RouterSample
per router every `report_sample_minutes` (offline routers too, which gives availability).

Time
----
Timestamps are stored as naive UTC. Reports take local dates (the `timezone` setting) and group by
local day / week / month, in Python, so SQLite and PostgreSQL give the same answers.
"""
from __future__ import annotations

import csv
import io
import logging
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import (Plan, Router, RouterSample, SaleRecord, SecurityEvent, Site, UsageRecord, User, Voucher,
                        VoucherBatch, utcnow)
from app.security import ROLE_LEVEL
from app.services.settings_service import get_setting

log = logging.getLogger("meshvoucher.reports")
MAX_DAYS = 731
CHUNK = 500  # stay well under SQLite's bound-parameter limit


# ------------------------------------------------------------------ ledger
def _sellers(db: Session, vouchers: list[Voucher]) -> dict[int, User]:
    """batch_id -> user who generated the batch."""
    batch_ids = {v.batch_id for v in vouchers if v.batch_id}
    if not batch_ids:
        return {}
    batches = db.query(VoucherBatch).filter(VoucherBatch.id.in_(batch_ids)).all()
    users = {u.id: u for u in db.query(User).filter(User.id.in_({b.created_by for b in batches})).all()}
    return {b.id: users[b.created_by] for b in batches if b.created_by in users}


def _new_record(v: Voucher, seller: User | None) -> SaleRecord:
    reseller = seller is not None and seller.role == "reseller"
    return SaleRecord(
        voucher_id=v.id, code=v.code, site_id=v.site_id, site_name=v.site.name if v.site else "",
        plan_id=v.plan_id, plan_name=v.plan.name if v.plan else "",
        seller_id=seller.id if seller else None, seller_name=seller.username if seller else "",
        seller_role=seller.role if seller else "", price=float(v.price or 0),
        commission=round(float(v.price or 0) * (seller.commission_percent or 0) / 100, 2) if reseller else 0.0,
        mac_address=v.mac_address or "", bytes_in=v.bytes_in or 0, bytes_out=v.bytes_out or 0,
        uptime_seconds=v.uptime_seconds or 0, activated_at=v.activated_at or utcnow())


def _hour(dt: datetime) -> datetime:
    return dt.replace(minute=0, second=0, microsecond=0)


def _growth(new: int, old: int) -> int:
    """Bytes used since the last pass. A counter that went down was reset on the router
    (user removed and pushed again): everything it shows now was used since then."""
    return new - old if new >= old else new


def _add_usage(db: Session, rows: dict[tuple[int, datetime], list]) -> None:
    """rows: (voucher_id, hour) -> [bytes_in, bytes_out, site_id, plan_id, seller_id]. Adds to the
    existing hour row or creates it. The caller commits."""
    rows = {k: x for k, x in rows.items() if x[0] or x[1]}
    by_hour: dict[datetime, list[int]] = defaultdict(list)
    for vid, hour in rows:
        by_hour[hour].append(vid)
    for hour, vids in by_hour.items():
        for i in range(0, len(vids), CHUNK):
            for u in db.query(UsageRecord).filter(UsageRecord.hour == hour,
                                                  UsageRecord.voucher_id.in_(vids[i:i + CHUNK])).all():
                x = rows.pop((u.voucher_id, hour))
                u.bytes_in += x[0]
                u.bytes_out += x[1]
    for (vid, hour), x in rows.items():
        db.add(UsageRecord(voucher_id=vid, hour=hour, bytes_in=x[0], bytes_out=x[1], site_id=x[2], plan_id=x[3],
                           seller_id=x[4]))


def sync_ledger(db: Session, vouchers: list[Voucher], backfill: bool = False) -> int:
    """Create ledger rows for newly activated vouchers, refresh usage on existing ones and record
    the traffic since the last pass by hour. Returns how many rows were created. The caller commits.
    backfill: the activations are old, so their traffic so far goes on the hour of first login."""
    sold = [v for v in vouchers if v.activated_at is not None]
    if not sold:
        return 0
    existing: dict[int, SaleRecord] = {}
    for i in range(0, len(sold), CHUNK):
        ids = [v.id for v in sold[i:i + CHUNK]]
        existing.update({r.voucher_id: r for r in db.query(SaleRecord).filter(SaleRecord.voucher_id.in_(ids)).all()})
    missing = [v for v in sold if v.id not in existing]
    sellers = _sellers(db, missing)
    now = _hour(utcnow())
    usage: dict[tuple[int, datetime], list] = {}
    for v in missing:
        rec = _new_record(v, sellers.get(v.batch_id))
        db.add(rec)
        usage[(v.id, _hour(rec.activated_at) if backfill else now)] = [
            rec.bytes_in, rec.bytes_out, rec.site_id, rec.plan_id, rec.seller_id]
    for v in sold:
        r = existing.get(v.id)
        if r:
            new_in, new_out = v.bytes_in or 0, v.bytes_out or 0
            usage[(v.id, now)] = [_growth(new_in, r.bytes_in or 0), _growth(new_out, r.bytes_out or 0),
                                  r.site_id, r.plan_id, r.seller_id]
            r.bytes_in, r.bytes_out = new_in, new_out
            r.uptime_seconds = v.uptime_seconds or 0
            if v.mac_address and not r.mac_address:
                r.mac_address = v.mac_address
    _add_usage(db, usage)
    return len(missing)


def backfill_ledger(db: Session) -> int:
    """Copy activations that happened before the ledger existed. Safe to run repeatedly."""
    q = (db.query(Voucher).outerjoin(SaleRecord, SaleRecord.voucher_id == Voucher.id)
         .filter(Voucher.activated_at.is_not(None), SaleRecord.id.is_(None)))
    created = 0
    while batch := q.limit(CHUNK).all():
        created += sync_ledger(db, batch, backfill=True)
        db.commit()
    if created:
        log.info("sales ledger: backfilled %d activations", created)
    return created


def backfill_usage(db: Session) -> int:
    """Once, when bandwidth history is first enabled: put each ledger row's traffic so far on the
    hour of its first login (the best we know). Later growth is then recorded hour by hour."""
    if db.query(UsageRecord.id).first():
        return 0
    cutoff = utcnow() - timedelta(days=get_setting(db, "report_usage_retention_days"))
    n, last = 0, 0
    while batch := (db.query(SaleRecord).filter(SaleRecord.id > last, SaleRecord.activated_at >= cutoff)
                    .order_by(SaleRecord.id).limit(CHUNK).all()):
        last = batch[-1].id
        rows = {(r.voucher_id, _hour(r.activated_at)): [r.bytes_in, r.bytes_out, r.site_id, r.plan_id, r.seller_id]
                for r in batch}
        _add_usage(db, rows)
        n += sum(1 for x in rows.values() if x[0] or x[1])
        db.commit()
    if n:
        log.info("bandwidth history: started from %d vouchers already in use", n)
    return n


# ------------------------------------------------------------------ router health history
_last_sample: dict[int, datetime] = {}


def sample_due(db: Session, router_id: int) -> bool:
    last = _last_sample.get(router_id)
    # 20 s of slack so a 60 s enforcement loop still lands on every N-minute slot
    return not last or utcnow() - last >= timedelta(minutes=get_setting(db, "report_sample_minutes"), seconds=-20)


def record_sample(db: Session, r: Router, online: bool, h: dict | None = None, users: int = 0) -> None:
    """Store a health sample at most every `report_sample_minutes`. The caller commits."""
    if not sample_due(db, r.id):
        return
    now = utcnow()
    _last_sample[r.id] = now
    h = h or {}
    total, free = h.get("total_memory") or 0, h.get("free_memory") or 0
    db.add(RouterSample(router_id=r.id, site_id=r.site_id, taken_at=now, online=online,
                        cpu=int(h.get("cpu_load") or 0) if online else 0,
                        memory=round((total - free) / total * 100) if online and total else 0,
                        users=users if online else 0))


def purge_samples(db: Session) -> None:
    cutoff = utcnow() - timedelta(days=get_setting(db, "report_sample_retention_days"))
    db.query(RouterSample).filter(RouterSample.taken_at < cutoff).delete(synchronize_session=False)
    cutoff = utcnow() - timedelta(days=get_setting(db, "report_usage_retention_days"))
    db.query(UsageRecord).filter(UsageRecord.hour < cutoff).delete(synchronize_session=False)
    db.commit()


# ------------------------------------------------------------------ who may open which report
REPORTS = ("financial", "bandwidth", "network")


def can_open(db: Session, user: User, kind: str) -> bool:
    return ROLE_LEVEL.get(user.role, 0) >= ROLE_LEVEL[get_setting(db, f"report_{kind}_role")]


def check_access(db: Session, user: User, kind: str) -> None:
    if not can_open(db, user, kind):
        raise HTTPException(403, f"Your role cannot open the {kind} report")


# ------------------------------------------------------------------ periods & buckets
def zone(db: Session):
    try:
        return ZoneInfo(get_setting(db, "timezone") or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return timezone.utc


def _utc(d: date, z) -> datetime:
    """Local midnight of `d` as naive UTC."""
    return datetime.combine(d, time.min, z).astimezone(timezone.utc).replace(tzinfo=None)


def _local(dt: datetime, z) -> datetime:
    return dt.replace(tzinfo=timezone.utc).astimezone(z)


class Period:
    def __init__(self, db: Session, start: date | None, end: date | None, group: str = "auto", fine: bool = False):
        self.z = zone(db)
        today = datetime.now(self.z).date()
        self.end = min(end or today, today)
        self.start = start or self.end - timedelta(days=29)
        if self.start > self.end:
            raise HTTPException(422, "Start date must be on or before the end date")
        self.days = (self.end - self.start).days + 1
        if self.days > MAX_DAYS:
            raise HTTPException(422, f"Choose a period of at most {MAX_DAYS} days")
        self.prev_end = self.start - timedelta(days=1)
        self.prev_start = self.prev_end - timedelta(days=self.days - 1)
        self.lo, self.mid, self.hi = _utc(self.prev_start, self.z), _utc(self.start, self.z), _utc(self.end + timedelta(days=1), self.z)
        if group == "auto":
            group = ("hour" if fine and self.days <= 2 else "day" if self.days <= 31
                     else "week" if self.days <= 120 else "month")
        if group not in ("hour", "day", "week", "month"):
            raise HTTPException(422, "group must be auto, hour, day, week or month")
        self.group = group

    def key(self, dt_utc: datetime) -> str:
        d = _local(dt_utc, self.z)
        if self.group == "hour":
            return d.strftime("%Y-%m-%dT%H:00")
        if self.group == "day":
            return d.date().isoformat()
        if self.group == "week":
            return (d.date() - timedelta(days=d.weekday())).isoformat()
        return d.date().replace(day=1).isoformat()

    def keys(self, start: date, end: date) -> list[str]:
        out, d = [], start
        if self.group == "hour":
            cur = datetime.combine(start, time.min)
            while cur.date() <= end:
                out.append(cur.strftime("%Y-%m-%dT%H:00"))
                cur += timedelta(hours=1)
            return out
        while d <= end:
            k = (d if self.group == "day" else d - timedelta(days=d.weekday()) if self.group == "week"
                 else d.replace(day=1)).isoformat()
            if not out or out[-1] != k:
                out.append(k)
            d += timedelta(days=1)
        return out

    def info(self) -> dict:
        return {"start": self.start.isoformat(), "end": self.end.isoformat(), "days": self.days,
                "previous_start": self.prev_start.isoformat(), "previous_end": self.prev_end.isoformat(),
                "group": self.group, "timezone": str(self.z)}


def _change(cur: float, prev: float) -> float | None:
    return None if not prev else round((cur - prev) / prev * 100, 1)


def _kpi(cur: float, prev: float, digits: int = 2) -> dict:
    fix = (lambda x: int(round(x))) if digits == 0 else (lambda x: round(x, digits))
    return {"value": fix(cur), "previous": fix(prev), "change": _change(cur, prev)}


def _site_scope(user: User, site_id: int | None) -> list[int] | None:
    """None = every site; otherwise the site ids this user may see in a report."""
    limited = user.role not in ("super_admin", "admin") and user.allowed_site_ids
    if site_id:
        if limited and site_id not in user.allowed_site_ids:
            raise HTTPException(403, "No access to this site")
        return [site_id]
    return list(user.allowed_site_ids) if limited else None


# ------------------------------------------------------------------ financial report
def _sales(db: Session, user: User, p: Period, site_id, plan_id, seller_id) -> list[SaleRecord]:
    q = db.query(SaleRecord).filter(SaleRecord.activated_at >= p.lo, SaleRecord.activated_at < p.hi)
    sites = _site_scope(user, site_id)
    if sites is not None:
        q = q.filter(SaleRecord.site_id.in_(sites))
    if user.role == "reseller":
        q = q.filter(SaleRecord.seller_id == user.id)
    elif seller_id:
        q = q.filter(SaleRecord.seller_id == seller_id)
    if plan_id:
        q = q.filter(SaleRecord.plan_id == plan_id)
    return q.order_by(SaleRecord.activated_at).all()


def _group(rows: list[SaleRecord], key, total: float) -> list[dict]:
    g: dict = defaultdict(lambda: {"count": 0, "revenue": 0.0, "commission": 0.0, "bytes": 0, "devices": set()})
    for r in rows:
        k = key(r)
        x = g[k]
        x["count"] += 1
        x["revenue"] += r.price
        x["commission"] += r.commission
        x["bytes"] += r.bytes_in + r.bytes_out
        if r.mac_address:
            x["devices"].add(r.mac_address)
    out = []
    for k, x in g.items():
        out.append({"key": k[0], "name": k[1], "count": x["count"], "revenue": round(x["revenue"], 2),
                    "commission": round(x["commission"], 2), "net": round(x["revenue"] - x["commission"], 2),
                    "share": round(x["revenue"] / total * 100, 1) if total else 0,
                    "avg_sale": round(x["revenue"] / x["count"], 2), "bytes": x["bytes"],
                    "avg_bytes": x["bytes"] // x["count"], "devices": len(x["devices"])})
    return sorted(out, key=lambda r: (-r["revenue"], -r["count"]))


def _totals(rows: list[SaleRecord]) -> dict:
    revenue = sum(r.price for r in rows)
    commission = sum(r.commission for r in rows)
    return {"revenue": revenue, "sales": len(rows), "avg_sale": revenue / len(rows) if rows else 0,
            "commission": commission, "net": revenue - commission,
            "devices": len({r.mac_address for r in rows if r.mac_address}),
            "bytes": sum(r.bytes_in + r.bytes_out for r in rows)}


def financial(db: Session, user: User, start=None, end=None, site_id=None, plan_id=None, seller_id=None,
              group="auto") -> dict:
    p = Period(db, start, end, group)
    rows = _sales(db, user, p, site_id, plan_id, seller_id)
    cur = [r for r in rows if r.activated_at >= p.mid]
    prev = [r for r in rows if r.activated_at < p.mid]
    t, pt = _totals(cur), _totals(prev)
    see_money_split = user.role in ("super_admin", "admin", "reseller")

    # time series, with the previous period aligned bucket-by-bucket for comparison
    keys, pkeys = p.keys(p.start, p.end), p.keys(p.prev_start, p.prev_end)
    rev, cnt, prev_rev = defaultdict(float), defaultdict(int), defaultdict(float)
    for r in cur:
        k = p.key(r.activated_at)
        rev[k] += r.price
        cnt[k] += 1
    for r in prev:
        prev_rev[p.key(r.activated_at)] += r.price
    series = [{"key": k, "revenue": round(rev[k], 2), "count": cnt[k],
               "previous_revenue": round(prev_rev[pkeys[i]], 2) if i < len(pkeys) else 0}
              for i, k in enumerate(keys)]

    # when do people buy: weekday x hour, local time
    heat = [[0] * 24 for _ in range(7)]
    for r in cur:
        d = _local(r.activated_at, p.z)
        heat[d.weekday()][d.hour] += 1

    # stock still to sell (current state) and sell-through over the period
    sites = _site_scope(user, site_id)
    vq = db.query(Voucher).filter(Voucher.status == "unused")
    bq = db.query(VoucherBatch).filter(VoucherBatch.created_at >= p.mid, VoucherBatch.created_at < p.hi)
    if sites is not None:
        vq, bq = vq.filter(Voucher.site_id.in_(sites)), bq.filter(VoucherBatch.site_id.in_(sites))
    if plan_id:
        vq, bq = vq.filter(Voucher.plan_id == plan_id), bq.filter(VoucherBatch.plan_id == plan_id)
    if user.role == "reseller":
        vq = vq.join(VoucherBatch, Voucher.batch_id == VoucherBatch.id).filter(VoucherBatch.created_by == user.id)
        bq = bq.filter(VoucherBatch.created_by == user.id)
    elif seller_id:
        vq = vq.join(VoucherBatch, Voucher.batch_id == VoucherBatch.id).filter(VoucherBatch.created_by == seller_id)
        bq = bq.filter(VoucherBatch.created_by == seller_id)
    plans = {pl.id: pl for pl in db.query(Plan).all()}
    stock: dict[int, dict] = {}
    for v in vq.all():
        s = stock.setdefault(v.plan_id, {"plan": plans[v.plan_id].name if v.plan_id in plans else f"#{v.plan_id}",
                                         "color": plans[v.plan_id].color if v.plan_id in plans else "", "count": 0, "value": 0.0})
        s["count"] += 1
        s["value"] = round(s["value"] + v.price, 2)
    generated = sum(b.quantity for b in bq.all())

    best = max(series, key=lambda x: x["revenue"]) if cur else None
    unused_count = sum(s["count"] for s in stock.values())
    daily_rate = t["sales"] / p.days
    out = {
        "currency": get_setting(db, "currency"), "period": p.info(), "can_see_commission": see_money_split,
        "kpis": {"revenue": _kpi(t["revenue"], pt["revenue"]), "sales": _kpi(t["sales"], pt["sales"], 0),
                 "avg_sale": _kpi(t["avg_sale"], pt["avg_sale"]), "devices": _kpi(t["devices"], pt["devices"], 0),
                 "bytes": _kpi(t["bytes"], pt["bytes"], 0)},
        "series": series,
        "by_plan": _group(cur, lambda r: (r.plan_id, r.plan_name), t["revenue"]),
        "by_site": _group(cur, lambda r: (r.site_id, r.site_name), t["revenue"]),
        "heatmap": heat,
        "best_bucket": {"key": best["key"], "revenue": best["revenue"], "count": best["count"]} if best else None,
        # stock cover = how many days the unsold vouchers last at this period's sales pace
        "inventory": {"unused_count": unused_count,
                      "unused_value": round(sum(s["value"] for s in stock.values()), 2),
                      "by_plan": sorted(stock.values(), key=lambda s: -s["value"]),
                      "generated": generated, "activated": t["sales"],
                      "daily_rate": round(daily_rate, 2),
                      "cover_days": round(unused_count / daily_rate, 1) if daily_rate else None},
    }
    for p_ in out["by_plan"]:
        p_["color"] = plans[p_["key"]].color if p_["key"] in plans else ""
    if see_money_split:
        out["kpis"]["commission"] = _kpi(t["commission"], pt["commission"])
        out["kpis"]["net"] = _kpi(t["net"], pt["net"])
    if user.role in ("super_admin", "admin"):
        sellers = _group(cur, lambda r: (r.seller_id, r.seller_name or "Unknown"), t["revenue"])
        roles = {r.seller_id: r.seller_role for r in cur}
        for s in sellers:
            s["role"] = roles.get(s["key"], "")
        out["by_seller"] = sellers
    return out


def financial_csv(db: Session, user: User, **kw) -> str:
    p = Period(db, kw.pop("start", None), kw.pop("end", None))
    rows = [r for r in _sales(db, user, p, kw.get("site_id"), kw.get("plan_id"), kw.get("seller_id"))
            if r.activated_at >= p.mid]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["activated_local", "code", "site", "plan", "seller", "seller_role", "price", "commission", "net",
                "device_mac", "download_bytes", "upload_bytes", "online_seconds"])
    for r in rows:
        w.writerow([_local(r.activated_at, p.z).strftime("%Y-%m-%d %H:%M"), r.code, r.site_name, r.plan_name,
                    r.seller_name, r.seller_role, f"{r.price:.2f}", f"{r.commission:.2f}",
                    f"{r.price - r.commission:.2f}", r.mac_address, r.bytes_out, r.bytes_in, r.uptime_seconds])
    return buf.getvalue()


# ------------------------------------------------------------------ network report
def _routers(db: Session, user: User, site_id: int | None) -> list[Router]:
    q = db.query(Router)
    sites = _site_scope(user, site_id)
    if sites is not None:
        q = q.filter(Router.site_id.in_(sites))
    return q.order_by(Router.name).all()


def _router_stats(samples: list[RouterSample]) -> dict:
    online = [s for s in samples if s.online]
    return {"samples": len(samples),
            "uptime": round(len(online) / len(samples) * 100, 2) if samples else None,
            "cpu_avg": round(sum(s.cpu for s in online) / len(online), 1) if online else None,
            "cpu_max": max((s.cpu for s in online), default=None),
            "mem_avg": round(sum(s.memory for s in online) / len(online), 1) if online else None,
            "users_peak": max((s.users for s in online), default=0),
            "users_avg": round(sum(s.users for s in online) / len(online), 1) if online else 0}


def network(db: Session, user: User, start=None, end=None, site_id=None, group="auto") -> dict:
    from app.services import security  # local import: security builds on sync, which imports this module

    p = Period(db, start, end, group, fine=True)
    routers = _routers(db, user, site_id)
    rids = [r.id for r in routers]
    samples = (db.query(RouterSample).filter(RouterSample.router_id.in_(rids), RouterSample.taken_at >= p.lo,
                                             RouterSample.taken_at < p.hi).order_by(RouterSample.taken_at).all()
               if rids else [])
    cur = [s for s in samples if s.taken_at >= p.mid]
    prev = [s for s in samples if s.taken_at < p.mid]
    step = max(1, get_setting(db, "report_sample_minutes"))

    def users_by_pass(ss):  # samples of one enforcement pass share a time slot: sum their users
        slots: dict[datetime, int] = defaultdict(int)
        for s in ss:
            if s.online:
                t = s.taken_at.replace(second=0, microsecond=0)
                slots[t - timedelta(minutes=t.minute % step)] += s.users
        return slots

    slots, prev_slots = users_by_pass(cur), users_by_pass(prev)
    keys = p.keys(p.start, p.end)
    peak, avg_users, n_users = defaultdict(int), defaultdict(int), defaultdict(int)
    for t, u in slots.items():
        k = p.key(t)
        peak[k] = max(peak[k], u)
        avg_users[k] += u
        n_users[k] += 1
    avail_on, avail_all = defaultdict(int), defaultdict(int)
    cpu: dict[int, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))
    per_router: dict[int, list[RouterSample]] = defaultdict(list)
    for s in cur:
        k = p.key(s.taken_at)
        avail_all[k] += 1
        avail_on[k] += s.online
        per_router[s.router_id].append(s)
        if s.online:
            cpu[s.router_id][k].append(s.cpu)

    # data used: hourly bandwidth history, counted when it was used
    sites = _site_scope(user, site_id)
    down, up, prev_bytes = defaultdict(int), defaultdict(int), 0
    for hour, b_in, b_out in _hourly(db, p, sites):
        if hour >= p.mid:
            k = p.key(hour)
            down[k] += b_out
            up[k] += b_in
        else:
            prev_bytes += b_in + b_out

    # security events first seen in the period
    eq = db.query(SecurityEvent).filter(SecurityEvent.first_seen >= p.lo, SecurityEvent.first_seen < p.hi)
    if sites is not None:
        eq = eq.filter(SecurityEvent.site_id.in_(sites))
    sev: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    kinds: dict[str, int] = defaultdict(int)
    sources: dict[str, int] = defaultdict(int)
    cur_events = prev_events = cur_critical = prev_critical = 0
    for e in eq.all():
        if e.first_seen >= p.mid:
            sev[p.key(e.first_seen)][e.severity] += e.count
            kinds[e.kind] += e.count
            if e.source_ip or e.mac_address:
                sources[e.source_ip or e.mac_address] += e.count
            cur_events += e.count
            cur_critical += e.count if e.severity == "critical" else 0
        else:
            prev_events += e.count
            prev_critical += e.count if e.severity == "critical" else 0

    site_names = {s.id: s.name for s in db.query(Site).all()}
    rows = []
    for r in routers:
        st = _router_stats(per_router.get(r.id, []))
        rows.append({"id": r.id, "name": r.name, "site": site_names.get(r.site_id, ""), "role": r.role,
                     "status": r.status, "model": r.model, "ros_version": r.ros_version,
                     "last_seen": r.last_seen.isoformat() if r.last_seen else None, **st})

    def fleet(ss):
        return round(sum(s.online for s in ss) / len(ss) * 100, 2) if ss else None

    online_cur = [s for s in cur if s.online]
    online_prev = [s for s in prev if s.online]
    peak_t = max(slots.items(), key=lambda kv: kv[1]) if slots else None
    first = db.query(RouterSample.taken_at).order_by(RouterSample.taken_at).first()
    bytes_cur = sum(down.values()) + sum(up.values())
    k_uptime, k_uptime_prev = fleet(cur), fleet(prev)
    cpu_cur = sum(s.cpu for s in online_cur) / len(online_cur) if online_cur else 0
    cpu_prev = sum(s.cpu for s in online_prev) / len(online_prev) if online_prev else 0
    return {
        "period": p.info(),
        "history_since": first[0].isoformat() if first else None,
        "sample_minutes": step,
        "security_retention_days": get_setting(db, "sec_event_retention_days"),
        "kpis": {
            "uptime": {"value": k_uptime, "previous": k_uptime_prev,
                       "change": None if k_uptime is None or k_uptime_prev is None else round(k_uptime - k_uptime_prev, 2)},
            "cpu_avg": _kpi(cpu_cur, cpu_prev, 1),
            "users_peak": {**_kpi(max(slots.values(), default=0), max(prev_slots.values(), default=0), 0),
                           "at": peak_t[0].isoformat() if peak_t else None},
            "bytes": _kpi(bytes_cur, prev_bytes, 0),
            "events": _kpi(cur_events, prev_events, 0),
            "critical": _kpi(cur_critical, prev_critical, 0),
            "routers": {"total": len(routers), "online": sum(r.status == "online" for r in routers)},
        },
        "series": [{"key": k, "users_peak": peak[k],
                    "users_avg": round(avg_users[k] / n_users[k], 1) if n_users[k] else 0,
                    "availability": round(avail_on[k] / avail_all[k] * 100, 2) if avail_all[k] else None,
                    "download": down[k], "upload": up[k],
                    "critical": sev[k]["critical"], "warning": sev[k]["warning"], "info": sev[k]["info"]}
                   for k in keys],
        "cpu": [{"router": r.name, "values": [round(sum(cpu[r.id][k]) / len(cpu[r.id][k]), 1) if cpu[r.id][k] else None
                                               for k in keys]}
                for r in routers if r.id in cpu],
        "routers": rows,
        "top_threats": [{"kind": k, "label": security.label(k), "count": n}
                        for k, n in sorted(kinds.items(), key=lambda kv: -kv[1])[:8]],
        "top_sources": [{"source": k, "count": n} for k, n in sorted(sources.items(), key=lambda kv: -kv[1])[:8]],
    }


def network_csv(db: Session, user: User, **kw) -> str:
    d = network(db, user, **kw)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["router", "site", "role", "status_now", "availability_pct", "cpu_avg_pct", "cpu_max_pct",
                "memory_avg_pct", "users_peak", "users_avg", "samples", "model", "routeros", "last_seen_utc"])
    for r in d["routers"]:
        w.writerow([r["name"], r["site"], r["role"], r["status"], r["uptime"], r["cpu_avg"], r["cpu_max"],
                    r["mem_avg"], r["users_peak"], r["users_avg"], r["samples"], r["model"], r["ros_version"],
                    r["last_seen"] or ""])
    return buf.getvalue()


# ------------------------------------------------------------------ bandwidth report
def _usage_query(db: Session, q, lo: datetime, hi: datetime, sites, plan_id=None, seller_id=None):
    q = q.filter(UsageRecord.hour >= lo, UsageRecord.hour < hi)
    if sites is not None:
        q = q.filter(UsageRecord.site_id.in_(sites))
    if plan_id:
        q = q.filter(UsageRecord.plan_id == plan_id)
    if seller_id:
        q = q.filter(UsageRecord.seller_id == seller_id)
    return q


def _hourly(db: Session, p: Period, sites, plan_id=None, seller_id=None) -> list[tuple[datetime, int, int]]:
    """(hour, upload, download) for the period and the one before it, summed in the database."""
    q = db.query(UsageRecord.hour, func.sum(UsageRecord.bytes_in), func.sum(UsageRecord.bytes_out))
    q = _usage_query(db, q, p.lo, p.hi, sites, plan_id, seller_id).group_by(UsageRecord.hour)
    return [(h, int(i or 0), int(o or 0)) for h, i, o in q.all()]


def _bw_scope(user: User, site_id, seller_id):
    sites = _site_scope(user, site_id)
    seller = user.id if user.role == "reseller" else seller_id
    return sites, seller


def _names(db: Session, col, ids) -> dict:
    """id -> name for plans / sites / sellers, falling back to the name kept in the ledger
    when the plan, site or user has since been deleted."""
    ids = {i for i in ids if i is not None}
    if not ids:
        return {}
    model, name_col, ledger_id, ledger_name = {
        "plan": (Plan, Plan.name, SaleRecord.plan_id, SaleRecord.plan_name),
        "site": (Site, Site.name, SaleRecord.site_id, SaleRecord.site_name),
        "seller": (User, User.username, SaleRecord.seller_id, SaleRecord.seller_name)}[col]
    out = dict(db.query(ledger_id, ledger_name).filter(ledger_id.in_(ids)).distinct().all())
    out.update(dict(db.query(model.id, name_col).filter(model.id.in_(ids)).all()))
    return out


def _bw_group(db: Session, user, p: Period, sites, plan_id, seller_id, col, kind: str, total: int) -> list[dict]:
    q = db.query(col, func.sum(UsageRecord.bytes_out), func.sum(UsageRecord.bytes_in),
                 func.count(func.distinct(UsageRecord.voucher_id)))
    rows = _usage_query(db, q, p.mid, p.hi, sites, plan_id, seller_id).group_by(col).all()
    names = _names(db, kind, [r[0] for r in rows])
    out = []
    for key, down, up, vouchers in rows:
        b = int(down or 0) + int(up or 0)
        out.append({"key": key, "name": names.get(key) or ("Unknown" if key is None else f"#{key}"),
                    "download": int(down or 0), "upload": int(up or 0), "bytes": b, "vouchers": vouchers,
                    "avg_bytes": b // vouchers if vouchers else 0,
                    "share": round(b / total * 100, 1) if total else 0})
    return sorted(out, key=lambda r: -r["bytes"])


def _top_vouchers(db: Session, p: Period, sites, plan_id, seller_id, limit: int | None = 20) -> list[dict]:
    total = func.sum(UsageRecord.bytes_in + UsageRecord.bytes_out)
    q = db.query(UsageRecord.voucher_id, func.sum(UsageRecord.bytes_out), func.sum(UsageRecord.bytes_in),
                 func.count(UsageRecord.id), func.min(UsageRecord.hour), func.max(UsageRecord.hour))
    q = _usage_query(db, q, p.mid, p.hi, sites, plan_id, seller_id).group_by(UsageRecord.voucher_id).order_by(total.desc())
    rows = (q.limit(limit) if limit else q).all()
    ledger: dict[int, SaleRecord] = {}
    ids = [r[0] for r in rows]
    for i in range(0, len(ids), CHUNK):
        ledger.update({r.voucher_id: r for r in db.query(SaleRecord).filter(SaleRecord.voucher_id.in_(ids[i:i + CHUNK])).all()})
    out = []
    for vid, down, up, hours, first, last in rows:
        r = ledger.get(vid)
        out.append({"voucher_id": vid, "code": r.code if r else f"#{vid}", "plan": r.plan_name if r else "",
                    "site": r.site_name if r else "", "seller": r.seller_name if r else "",
                    "mac": r.mac_address if r else "", "price": r.price if r else 0,
                    "download": int(down or 0), "upload": int(up or 0), "bytes": int(down or 0) + int(up or 0),
                    "hours_active": hours, "first": first.isoformat(), "last": last.isoformat()})
    return out


def _top_devices(db: Session, p: Period, sites, plan_id, seller_id, limit: int = 20) -> list[dict]:
    total = func.sum(UsageRecord.bytes_in + UsageRecord.bytes_out)
    q = (db.query(SaleRecord.mac_address, func.sum(UsageRecord.bytes_out), func.sum(UsageRecord.bytes_in),
                  func.count(func.distinct(UsageRecord.voucher_id)))
         .join(SaleRecord, SaleRecord.voucher_id == UsageRecord.voucher_id).filter(SaleRecord.mac_address != ""))
    q = _usage_query(db, q, p.mid, p.hi, sites, plan_id, seller_id).group_by(SaleRecord.mac_address).order_by(total.desc())
    return [{"mac": mac, "download": int(d or 0), "upload": int(u or 0), "bytes": int(d or 0) + int(u or 0), "vouchers": n}
            for mac, d, u, n in q.limit(limit).all()]


def bandwidth(db: Session, user: User, start=None, end=None, site_id=None, plan_id=None, seller_id=None,
              group="auto") -> dict:
    p = Period(db, start, end, group, fine=True)
    sites, seller = _bw_scope(user, site_id, seller_id)
    hourly = _hourly(db, p, sites, plan_id, seller)
    cur = [h for h in hourly if h[0] >= p.mid]
    prev = [h for h in hourly if h[0] < p.mid]
    down, up = sum(h[2] for h in cur), sum(h[1] for h in cur)
    p_down, p_up = sum(h[2] for h in prev), sum(h[1] for h in prev)
    total, p_total = down + up, p_down + p_up

    def active(lo, hi):
        q = db.query(func.count(func.distinct(UsageRecord.voucher_id)))
        return _usage_query(db, q, lo, hi, sites, plan_id, seller).scalar() or 0

    n_cur, n_prev = active(p.mid, p.hi), active(p.lo, p.mid)

    keys, pkeys = p.keys(p.start, p.end), p.keys(p.prev_start, p.prev_end)
    sd, su, sp = defaultdict(int), defaultdict(int), defaultdict(int)
    heat = [[0] * 24 for _ in range(7)]
    for hour, b_in, b_out in cur:
        k = p.key(hour)
        sd[k] += b_out
        su[k] += b_in
        d = _local(hour, p.z)
        heat[d.weekday()][d.hour] += b_in + b_out
    for hour, b_in, b_out in prev:
        sp[p.key(hour)] += b_in + b_out
    series = [{"key": k, "download": sd[k], "upload": su[k],
               "previous": sp[pkeys[i]] if i < len(pkeys) else 0} for i, k in enumerate(keys)]

    busiest = max(cur, key=lambda h: h[1] + h[2]) if cur else None
    first = db.query(func.min(UsageRecord.hour)).scalar()
    out = {
        "period": p.info(),
        "history_since": first.isoformat() if first else None,
        "retention_days": get_setting(db, "report_usage_retention_days"),
        "kpis": {
            "bytes": _kpi(total, p_total, 0), "download": _kpi(down, p_down, 0), "upload": _kpi(up, p_up, 0),
            "vouchers": _kpi(n_cur, n_prev, 0),
            "avg_per_voucher": _kpi(total / n_cur if n_cur else 0, p_total / n_prev if n_prev else 0, 0),
            "daily_avg": _kpi(total / p.days, p_total / p.days, 0),
            # average throughput over the busiest hour, in megabits per second
            "busiest_hour": {"at": busiest[0].isoformat() if busiest else None,
                             "bytes": busiest[1] + busiest[2] if busiest else 0,
                             "mbps": round((busiest[1] + busiest[2]) * 8 / 3600 / 1e6, 2) if busiest else 0},
        },
        "series": series,
        "heatmap": heat,
        "by_plan": _bw_group(db, user, p, sites, plan_id, seller, UsageRecord.plan_id, "plan", total),
        "by_site": _bw_group(db, user, p, sites, plan_id, seller, UsageRecord.site_id, "site", total),
        "top_vouchers": _top_vouchers(db, p, sites, plan_id, seller),
        "top_devices": _top_devices(db, p, sites, plan_id, seller),
    }
    plans = {pl.id: pl for pl in db.query(Plan).all()}
    for g in out["by_plan"]:
        pl = plans.get(g["key"])
        g["color"] = pl.color if pl else ""
        g["quota_mb"] = pl.data_limit_mb if pl else 0
    if user.role in ("super_admin", "admin"):
        out["by_seller"] = _bw_group(db, user, p, sites, plan_id, seller, UsageRecord.seller_id, "seller", total)
    if can_open(db, user, "financial"):
        # money per unit of data: revenue from sales in the period over the data used in it
        sales = _sales(db, user, p, site_id, plan_id, seller_id)
        revenue = sum(r.price for r in sales if r.activated_at >= p.mid)
        p_revenue = sum(r.price for r in sales if r.activated_at < p.mid)
        gb, p_gb = total / 2 ** 30, p_total / 2 ** 30
        out["currency"] = get_setting(db, "currency")
        out["kpis"]["revenue_per_gb"] = _kpi(revenue / gb if gb else 0, p_revenue / p_gb if p_gb else 0)
        sold = defaultdict(float)
        for r in sales:
            if r.activated_at >= p.mid:
                sold[r.plan_id] += r.price
        for g in out["by_plan"]:
            g["revenue"] = round(sold.get(g["key"], 0), 2)
            g["revenue_per_gb"] = round(g["revenue"] / (g["bytes"] / 2 ** 30), 2) if g["bytes"] else None
    return out


def bandwidth_csv(db: Session, user: User, start=None, end=None, site_id=None, plan_id=None, seller_id=None) -> str:
    p = Period(db, start, end)
    sites, seller = _bw_scope(user, site_id, seller_id)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["code", "site", "plan", "seller", "device_mac", "download_bytes", "upload_bytes", "total_bytes",
                "hours_with_traffic", "first_traffic_local", "last_traffic_local"])
    fmt = lambda s: _local(datetime.fromisoformat(s), p.z).strftime("%Y-%m-%d %H:00")  # noqa: E731
    for r in _top_vouchers(db, p, sites, plan_id, seller, limit=None):
        w.writerow([r["code"], r["site"], r["plan"], r["seller"], r["mac"], r["download"], r["upload"], r["bytes"],
                    r["hours_active"], fmt(r["first"]), fmt(r["last"])])
    return buf.getvalue()
