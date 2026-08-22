from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.db.session import get_db
from app.api.deps import get_current_user
from app.models.models import User, Contract, Approval, ApprovalDecision, ContractStatus
from app.schemas.schemas import ApprovalOut, ApprovalDecisionRequest, WorkflowCreate, WorkflowOut
from app.services.workflow.engine import decide, start_workflow, select_workflow_for
from app.services.workflow.engine import DEFAULT_WORKFLOW, HIGH_VALUE_WORKFLOW, LOW_RISK_WORKFLOW
from app.services.audit.chain import append as audit_append

router = APIRouter(prefix="/approvals", tags=["approvals"])


@router.get("/inbox", response_model=List[ApprovalOut])
def inbox(db: Session = Depends(get_db), actor: User = Depends(get_current_user)):
    """Pending approvals assigned to or actionable by the current user."""
    q = db.query(Approval).filter(Approval.decision == ApprovalDecision.PENDING.value)
    if actor.role == "admin":
        return q.order_by(Approval.due_at.asc()).all()
    # users see steps for their role; managers can also see manager-assigned
    q = q.filter((Approval.assignee_id == actor.id) | (Approval.required_role == actor.role))
    return q.order_by(Approval.due_at.asc()).all()


@router.get("/contract/{contract_id}", response_model=List[ApprovalOut])
def contract_approvals(contract_id: str, db: Session = Depends(get_db),
                        actor: User = Depends(get_current_user)):
    return db.query(Approval).filter(Approval.contract_id == contract_id).order_by(
        Approval.step_index.asc()).all()


@router.post("/{approval_id}/decide", response_model=ApprovalOut)
def decide_approval(approval_id: str, payload: ApprovalDecisionRequest,
                     db: Session = Depends(get_db),
                     actor: User = Depends(get_current_user)):
    ap = db.query(Approval).filter(Approval.id == approval_id).first()
    if not ap:
        raise HTTPException(status_code=404, detail="Approval not found")
    if ap.decision != ApprovalDecision.PENDING.value:
        raise HTTPException(status_code=400, detail="Approval already decided")
    try:
        contract = decide(db, ap, actor, payload.decision, payload.comments)
    except (PermissionError, ValueError) as e:
        raise HTTPException(status_code=403, detail=str(e))

    audit_append(db, actor=actor, action="approval.decide", resource_type="approval",
                 resource_id=str(ap.id),
                 payload={"decision": payload.decision, "comments": payload.comments,
                          "contract_id": str(ap.contract_id)})
    db.commit()
    db.refresh(ap)
    return ap


@router.get("/workflows", response_model=List[WorkflowOut])
def list_workflows(db: Session = Depends(get_db),
                    actor: User = Depends(get_current_user)):
    return db.query(ApprovalWorkflow).order_by(ApprovalWorkflow.name.asc()).all()


@router.post("/workflows", response_model=WorkflowOut)
def create_workflow(payload: WorkflowCreate, db: Session = Depends(get_db),
                     actor: User = Depends(get_current_user)):
    if actor.role not in {"admin", "legal"}:
        raise HTTPException(status_code=403, detail="Admin or legal only")
    wf = ApprovalWorkflow(name=payload.name, description=payload.description,
                          definition=payload.definition, is_default=payload.is_default or False)
    db.add(wf)
    db.flush()
    audit_append(db, actor=actor, action="workflow.create", resource_type="workflow",
                 resource_id=str(wf.id), payload={"name": wf.name})
    db.commit()
    db.refresh(wf)
    return wf


@router.post("/workflows/seed-defaults")
def seed_defaults(db: Session = Depends(get_db),
                   actor: User = Depends(get_current_user)):
    if actor.role not in {"admin", "legal"}:
        raise HTTPException(status_code=403, detail="Admin or legal only")
    added = []
    for cfg in [DEFAULT_WORKFLOW, HIGH_VALUE_WORKFLOW, LOW_RISK_WORKFLOW]:
        if not db.query(ApprovalWorkflow).filter(ApprovalWorkflow.name == cfg["name"]).first():
            wf = ApprovalWorkflow(**cfg)
            db.add(wf)
            db.flush()
            added.append(wf.name)
    audit_append(db, actor=actor, action="workflow.seed", payload={"added": added})
    db.commit()
    return {"added": added}
