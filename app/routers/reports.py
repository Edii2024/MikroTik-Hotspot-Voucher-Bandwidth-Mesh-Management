"""Financial, bandwidth and network reports (JSON for the panel and the mobile app, CSV for spreadsheets).

Who may open each report is a setting (report_<kind>_role), checked here on every request."""
from datetime import date

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import current_user
from app.models import User
from app.services import reports

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])
GROUP = Query("auto", pattern="^(auto|hour|day|week|month)$")


def allowed(kind: str):
    def dep(db: Session = Depends(get_db), user: User = Depends(current_user)) -> User:
        reports.check_access(db, user, kind)
        return user
    return dep


def _csv(body: str, name: str) -> Response:
    # BOM so Excel opens UTF-8 (site/plan names with accents) correctly
    return Response("﻿" + body, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/access")
def access(db: Session = Depends(get_db), user: User = Depends(current_user)):
    """Which reports the signed-in user may open, so the panel and the app only show those tabs."""
    return {k: reports.can_open(db, user, k) for k in reports.REPORTS}


@router.get("/financial")
def financial(start: date | None = None, end: date | None = None, site_id: int | None = None,
              plan_id: int | None = None, seller_id: int | None = None, group: str = GROUP,
              db: Session = Depends(get_db), user: User = Depends(allowed("financial"))):
    """Revenue, sales, commission and stock for a period (local dates, inclusive), compared with the
    period of the same length just before it. Resellers only see their own sales."""
    return reports.financial(db, user, start, end, site_id, plan_id, seller_id, group)


@router.get("/financial.csv")
def financial_csv(start: date | None = None, end: date | None = None, site_id: int | None = None,
                  plan_id: int | None = None, seller_id: int | None = None,
                  db: Session = Depends(get_db), user: User = Depends(allowed("financial"))):
    body = reports.financial_csv(db, user, start=start, end=end, site_id=site_id, plan_id=plan_id, seller_id=seller_id)
    return _csv(body, f"sales-{start or 'last-30-days'}-{end or 'today'}.csv")


@router.get("/network")
def network(start: date | None = None, end: date | None = None, site_id: int | None = None, group: str = GROUP,
            db: Session = Depends(get_db), user: User = Depends(allowed("network"))):
    """Availability, load, users online, data used and security events for a period."""
    return reports.network(db, user, start, end, site_id, group)


@router.get("/network.csv")
def network_csv(start: date | None = None, end: date | None = None, site_id: int | None = None,
                db: Session = Depends(get_db), user: User = Depends(allowed("network"))):
    body = reports.network_csv(db, user, start=start, end=end, site_id=site_id)
    return _csv(body, f"network-{start or 'last-30-days'}-{end or 'today'}.csv")


@router.get("/bandwidth")
def bandwidth(start: date | None = None, end: date | None = None, site_id: int | None = None,
              plan_id: int | None = None, seller_id: int | None = None, group: str = GROUP,
              db: Session = Depends(get_db), user: User = Depends(allowed("bandwidth"))):
    """Data downloaded and uploaded, counted on the hour it was used: trend, busiest hours, by plan,
    site and seller, top vouchers and devices. Resellers only see their own vouchers."""
    return reports.bandwidth(db, user, start, end, site_id, plan_id, seller_id, group)


@router.get("/bandwidth.csv")
def bandwidth_csv(start: date | None = None, end: date | None = None, site_id: int | None = None,
                  plan_id: int | None = None, seller_id: int | None = None,
                  db: Session = Depends(get_db), user: User = Depends(allowed("bandwidth"))):
    """One row per voucher with traffic in the period."""
    body = reports.bandwidth_csv(db, user, start, end, site_id, plan_id, seller_id)
    return _csv(body, f"bandwidth-{start or 'last-30-days'}-{end or 'today'}.csv")
