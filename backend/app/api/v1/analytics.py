from datetime import datetime, timedelta, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func, select

from app.db.session import get_db
from app.api.deps import get_current_user
from app.models.models import (
    User, Contract, Approval, ApprovalDecision, Obligation, RiskFinding, ContractStatus
)
from app.schemas.schemas import (
    AnalyticsOverview, RiskDistribution, ContractByType,
    BottleneckStep, ApprovalTimelinePoint,
)

router = APIRouter(prefix="/analytics", tags=["analytics"])


def _scope_query(q, actor: User):
    if actor.role == "requester":
        return q.filter(Contract.owner_id == actor.id)
    return q


@router.get("/overview", response_model=AnalyticsOverview)
def overview(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    cq = _scope_query(db.query(Contract), actor)
    total_contracts = cq.count()
    active_contracts = cq.filter(Contract.status == ContractStatus.ACTIVE.value).count()
    pending_approvals = db.query(Approval).filter(
        Approval.decision == ApprovalDecision.PENDING.value
    ).count()
    now = datetime.now(timezone.utc)
    overdue = db.query(Approval).filter(
        Approval.decision == ApprovalDecision.PENDING.value,
        Approval.due_at < now
    ).count()
    high_risk = cq.filter(Contract.risk_level.in_(["high", "critical"])).count()
    horizon = now + timedelta(days=30)
    obligations_due = cq.join(Obligation, Obligation.contract_id == Contract.id).filter(
        Obligation.due_date != None,
        Obligation.due_date <= horizon,
        Obligation.status != "completed",
    ).count()
    horizon_r = now + timedelta(days=60)
    renewals = cq.filter(
        Contract.expiration_date != None,
        Contract.expiration_date <= horizon_r,
    ).count()
    total_value = cq.with_entities(func.coalesce(func.sum(Contract.value_amount), 0)).scalar() or 0
    return AnalyticsOverview(
        total_contracts=total_contracts,
        active_contracts=active_contracts,
        pending_approvals=pending_approvals,
        overdue_approvals=overdue,
        high_risk_count=high_risk,
        obligations_due_30d=obligations_due,
        renewals_due_60d=renewals,
        total_value=float(total_value),
    )


@router.get("/risk-distribution", response_model=List[RiskDistribution])
def risk_distribution(db: Session = Depends(get_db),
                       actor: User = Depends(get_current_user)):
    cq = _scope_query(db.query(Contract), actor)
    rows = cq.with_entities(Contract.risk_level, func.count(Contract.id))\
        .group_by(Contract.risk_level).all()
    out = [{"level": r[0] or "low", "count": r[1]} for r in rows]
    # ensure all buckets present
    have = {o["level"] for o in out}
    for level in ("low", "medium", "high", "critical"):
        if level not in have:
            out.append({"level": level, "count": 0})
    return out


@router.get("/by-type", response_model=List[ContractByType])
def by_type(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    cq = _scope_query(db.query(Contract), actor)
    rows = cq.with_entities(Contract.contract_type, func.count(Contract.id))\
        .group_by(Contract.contract_type).all()
    return [{"contract_type": r[0], "count": r[1]} for r in rows]


@router.get("/bottlenecks", response_model=List[BottleneckStep])
def bottlenecks(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    # average duration between step assignment and decision
    decided = db.query(Approval).filter(Approval.decided_at.isnot(None)).all()
    by_step: dict[str, list[float]] = {}
    pending_counts: dict[str, int] = {}
    for ap in decided:
        if ap.created_at and ap.decided_at:
            hours = (ap.decided_at - ap.created_at).total_seconds() / 3600.0
            by_step.setdefault(ap.step_name, []).append(hours)
    pending = db.query(Approval).filter(Approval.decision == ApprovalDecision.PENDING.value).all()
    for ap in pending:
        pending_counts[ap.step_name] = pending_counts.get(ap.step_name, 0) + 1
    out = []
    for step, hours in by_step.items():
        avg = sum(hours) / len(hours)
        out.append({
            "step_name": step,
            "average_hours": round(avg, 2),
            "pending_count": pending_counts.get(step, 0),
        })
    out.sort(key=lambda x: x["average_hours"], reverse=True)
    return out


@router.get("/approval-timeline", response_model=List[ApprovalTimelinePoint])
def approval_timeline(db: Session = Depends(get_db),
                       actor: User = Depends(get_current_user),
                       days: int = 30):
    end = datetime.now(timezone.utc).date()
    start = end - timedelta(days=days)
    approved = db.query(Approval).filter(Approval.decided_at.isnot(None)).all()
    buckets: dict[str, dict[str, int]] = {}
    for d in range(days + 1):
        day = (start + timedelta(days=d)).isoformat()
        buckets[day] = {"submitted": 0, "approved": 0, "rejected": 0}
    for ap in approved:
        if not ap.decided_at:
            continue
        day = ap.decided_at.date().isoformat()
        if day not in buckets:
            continue
        if ap.decision == ApprovalDecision.APPROVED.value:
            buckets[day]["approved"] += 1
        elif ap.decision == ApprovalDecision.REJECTED.value:
            buckets[day]["rejected"] += 1
    submitted = db.query(Approval).all()
    for ap in submitted:
        day = ap.created_at.date().isoformat()
        if day in buckets:
            buckets[day]["submitted"] += 1
    out = []
    for day in sorted(buckets.keys()):
        out.append(ApprovalTimelinePoint(date=day, **buckets[day]))
    return out


@router.get("/obligations-summary")
def obligations_summary(db: Session = Depends(get_db),
                         actor: User = Depends(get_current_user)):
    cq = _scope_query(db.query(Contract), actor)
    q = cq.join(Obligation, Obligation.contract_id == Contract.id)
    by_status = q.with_entities(Obligation.status, func.count(Obligation.id))\
        .group_by(Obligation.status).all()
    by_priority = q.with_entities(Obligation.priority, func.count(Obligation.id))\
        .group_by(Obligation.priority).all()
    return {
        "by_status": [{"status": s, "count": c} for s, c in by_status],
        "by_priority": [{"priority": p, "count": c} for p, c in by_priority],
    }


@router.get("/risk-trend")
def risk_trend(db: Session = Depends(get_db),
                actor: User = Depends(get_current_user),
                days: int = 30):
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    rows = db.query(RiskFinding).filter(RiskFinding.created_at >= start).all()
    by_day: dict[str, dict[str, int]] = {}
    for r in rows:
        d = r.created_at.date().isoformat()
        by_day.setdefault(d, {"low": 0, "medium": 0, "high": 0, "critical": 0})
        by_day[d][r.severity] = by_day[d].get(r.severity, 0) + 1
    out = []
    for d in sorted(by_day.keys()):
        out.append({"date": d, **by_day[d]})
    return out
