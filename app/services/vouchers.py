import secrets
import string

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Plan, Site, User, Voucher, VoucherBatch
from app.services.settings_service import get_setting

AMBIGUOUS = set("0O1IL")
CHARSETS = {
    "numeric": string.digits,
    "alpha_upper": string.ascii_uppercase,
    "alnum_upper": string.ascii_uppercase + string.digits,
    "alnum_mixed": string.ascii_letters + string.digits,
}


def make_code(length: int, charset: str, exclude_ambiguous: bool, prefix: str = "") -> str:
    chars = CHARSETS[charset]
    if exclude_ambiguous and charset != "numeric":
        chars = "".join(c for c in chars if c.upper() not in AMBIGUOUS)
    return prefix + "".join(secrets.choice(chars) for _ in range(length))


def generate_batch(db: Session, user: User, site: Site, plan: Plan, quantity: int, note: str = "",
                   prefix: str | None = None, code_length: int | None = None,
                   same_password: bool | None = None) -> tuple[VoucherBatch, list[Voucher]]:
    length = code_length or get_setting(db, "voucher_code_length")
    charset = get_setting(db, "voucher_charset")
    excl = get_setting(db, "voucher_exclude_ambiguous")
    prefix = get_setting(db, "voucher_prefix") if prefix is None else prefix
    same_pw = get_setting(db, "voucher_same_password") if same_password is None else same_password

    total = round(plan.price * quantity, 2)
    if user.role == "reseller":
        cost = round(total * (1 - user.commission_percent / 100), 2)
        if get_setting(db, "reseller_requires_credit") and user.credit < cost:
            raise HTTPException(402, f"Insufficient credit: need {cost}, have {user.credit}")
        user.credit = round(user.credit - cost, 2)

    batch = VoucherBatch(site_id=site.id, plan_id=plan.id, created_by=user.id, quantity=quantity,
                         note=note, total_value=total)
    db.add(batch)
    db.flush()

    existing = {c for (c,) in db.query(Voucher.code).filter(Voucher.code.like(f"{prefix}%")).all()} if prefix \
        else set()
    codes: set[str] = set()
    attempts = 0
    while len(codes) < quantity:
        attempts += 1
        if attempts > quantity * 50:
            raise HTTPException(400, "Code space exhausted - increase code length")
        c = make_code(length, charset, excl, prefix)
        if c in codes or c in existing:
            continue
        if not prefix and db.query(Voucher.id).filter(Voucher.code == c).first():
            continue
        codes.add(c)

    vouchers = []
    for c in codes:
        pw = c if same_pw else make_code(max(4, length // 2), "numeric", False)
        v = Voucher(code=c, password=pw, site_id=site.id, plan_id=plan.id, batch_id=batch.id, price=plan.price)
        v.plan = plan
        vouchers.append(v)
    db.add_all(vouchers)
    db.commit()
    return batch, vouchers
