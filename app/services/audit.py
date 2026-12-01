from sqlalchemy.orm import Session

from app.models import AuditLog, User


def log(db: Session, user: User | None, action: str, target: str = "", details: dict | None = None,
        ip: str = "", commit: bool = True) -> None:
    db.add(AuditLog(user_id=user.id if user else None,
                    username=user.username if user else "system",
                    action=action, target=target, details=details or {}, ip=ip))
    if commit:
        db.commit()
