import io
import re
import secrets
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status, Query
from sqlalchemy.orm import Session
from sqlalchemy import select, or_, and_

from app.db.session import get_db
from app.api.deps import get_current_user, require_role, client_ip
from app.models.models import (
    User, Contract, ContractVersion, Clause, ContractMetadata, RiskFinding,
    ContractStatus, ApprovalWorkflow, Approval, ApprovalDecision, RiskLevel
)
from app.schemas.schemas import (
    ContractCreate, ContractUpdate, ContractOut, VersionOut, ClauseOut,
    RiskOut, AnalysisOut, VersionDiffOut
)
from app.services.storage import get_storage, sha256_bytes, sha256_stream
from app.services.parser import parse_document
from app.services.ai.clauses import extract_clauses, classify_clauses_batch
from app.services.ai.embeddings import encode, fit_corpus
from app.services.ai.risk import detect_risks, overall_risk_score
from app.services.ai.llm import summarize_heuristic, extract_metadata_heuristic
from app.services.ai.compare import compare_versions
from app.services.obligations import extract_obligations_from_clauses, compute_renewal_alerts
from app.services.audit.chain import append as audit_append
from app.services.workflow.engine import start_workflow, select_workflow_for

router = APIRouter(prefix="/contracts", tags=["contracts"])


def _gen_contract_number() -> str:
    return f"CT-{datetime.now(timezone.utc).strftime('%Y%m%d')}-{secrets.token_hex(3).upper()}"


def _user_can_view(user: User, contract: Contract) -> bool:
    if user.role == "admin":
        return True
    if user.role == "requester":
        return contract.owner_id == user.id
    return user.role in {"legal", "finance", "manager", "compliance", "executive"}


@router.post("", response_model=ContractOut, status_code=status.HTTP_201_CREATED)
def create_contract(payload: ContractCreate, db: Session = Depends(get_db),
                     actor: User = Depends(get_current_user)):
    contract = Contract(
        title=payload.title,
        contract_number=_gen_contract_number(),
        contract_type=payload.contract_type,
        counterparty=payload.counterparty,
        department=payload.department,
        value_amount=payload.value_amount,
        value_currency=payload.value_currency or "USD",
        effective_date=payload.effective_date,
        expiration_date=payload.expiration_date,
        auto_renew=payload.auto_renew or False,
        renewal_notice_days=payload.renewal_notice_days or 60,
        description=payload.description,
        tags=payload.tags or [],
        template_id=payload.template_id,
        parent_contract_id=payload.parent_contract_id,
        owner_id=actor.id,
        status=ContractStatus.DRAFT.value,
        is_amendment=bool(payload.parent_contract_id),
    )
    db.add(contract)
    db.flush()
    audit_append(db, actor=actor, action="contract.create", resource_type="contract",
                 resource_id=str(contract.id),
                 payload={"title": contract.title, "type": contract.contract_type})
    db.commit()
    db.refresh(contract)
    return contract


@router.get("", response_model=List[ContractOut])
def list_contracts(
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
    q: Optional[str] = None,
    status: Optional[str] = None,
    contract_type: Optional[str] = None,
    owner_id: Optional[str] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
):
    stmt = select(Contract)
    if actor.role == "requester":
        stmt = stmt.where(Contract.owner_id == actor.id)
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(or_(
            Contract.title.ilike(like),
            Contract.counterparty.ilike(like),
            Contract.contract_number.ilike(like),
        ))
    if status:
        stmt = stmt.where(Contract.status == status)
    if contract_type:
        stmt = stmt.where(Contract.contract_type == contract_type)
    if owner_id:
        stmt = stmt.where(Contract.owner_id == owner_id)
    stmt = stmt.order_by(Contract.updated_at.desc()).offset(skip).limit(limit)
    return db.execute(stmt).scalars().all()


@router.get("/{contract_id}", response_model=ContractOut)
def get_contract(contract_id: str, db: Session = Depends(get_db),
                  actor: User = Depends(get_current_user)):
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    if not _user_can_view(actor, c):
        raise HTTPException(status_code=403, detail="Not authorized to view this contract")
    return c


@router.patch("/{contract_id}", response_model=ContractOut)
def update_contract(contract_id: str, payload: ContractUpdate, db: Session = Depends(get_db),
                     actor: User = Depends(get_current_user)):
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    if actor.role not in {"admin", "legal"} and c.owner_id != actor.id:
        raise HTTPException(status_code=403, detail="Only owner, legal, or admin may edit")
    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(c, k, v)
    db.flush()
    audit_append(db, actor=actor, action="contract.update", resource_type="contract",
                 resource_id=str(c.id), payload=data)
    db.commit()
    db.refresh(c)
    return c


@router.post("/{contract_id}/versions", response_model=VersionOut,
             status_code=status.HTTP_201_CREATED)
async def upload_version(
    contract_id: str,
    file: UploadFile = File(...),
    version_label: Optional[str] = Form(None),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    if actor.role not in {"admin", "legal"} and c.owner_id != actor.id:
        raise HTTPException(status_code=403, detail="Only owner, legal, or admin may upload")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    storage = get_storage()
    last_version = db.query(ContractVersion).filter(
        ContractVersion.contract_id == contract_id
    ).order_by(ContractVersion.version_number.desc()).first()
    next_n = (last_version.version_number + 1) if last_version else 1

    sha = sha256_bytes(data)
    text, pages, page_text, mime = parse_document(file.filename or "upload", data)
    storage_key = f"contracts/{c.id}/v{next_n}_{sha[:10]}_{file.filename}"
    storage.put(storage_key, data)

    version = ContractVersion(
        contract_id=c.id,
        version_number=next_n,
        version_label=version_label or ("amendment" if next_n > 1 else "initial"),
        storage_key=storage_key,
        original_filename=file.filename,
        mime_type=mime,
        size_bytes=len(data),
        sha256_hash=sha,
        page_count=pages,
        content_text=text,
        created_by=actor.id,
    )
    db.add(version)
    db.flush()

    # Update embedding for version (mean of clause embeddings later, store now)
    db.flush()
    audit_append(db, actor=actor, action="contract.version.upload", resource_type="contract_version",
                 resource_id=str(version.id), payload={"contract_id": str(c.id),
                                                       "version": next_n, "sha256": sha,
                                                       "pages": pages})
    db.commit()
    db.refresh(version)
    return version


@router.get("/{contract_id}/versions", response_model=List[VersionOut])
def list_versions(contract_id: str, db: Session = Depends(get_db),
                   actor: User = Depends(get_current_user)):
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    if not _user_can_view(actor, c):
        raise HTTPException(status_code=403, detail="Not authorized")
    return db.query(ContractVersion).filter(
        ContractVersion.contract_id == contract_id
    ).order_by(ContractVersion.version_number.desc()).all()


@router.get("/{contract_id}/versions/{version_id}", response_model=VersionOut)
def get_version(contract_id: str, version_id: str, db: Session = Depends(get_db),
                 actor: User = Depends(get_current_user)):
    v = db.query(ContractVersion).filter(ContractVersion.id == version_id,
                                          ContractVersion.contract_id == contract_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="Version not found")
    return v


@router.get("/{contract_id}/versions/{version_id}/download")
def download_version(contract_id: str, version_id: str,
                      db: Session = Depends(get_db),
                      actor: User = Depends(get_current_user)):
    v = db.query(ContractVersion).filter(ContractVersion.id == version_id,
                                          ContractVersion.contract_id == contract_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="Version not found")
    storage = get_storage()
    if not storage.exists(v.storage_key):
        raise HTTPException(status_code=410, detail="Underlying file missing from storage")
    data = storage.get(v.storage_key)
    # Verify hash on each download
    recomputed = sha256_bytes(data)
    if recomputed != v.sha256_hash:
        raise HTTPException(status_code=500, detail="Stored file hash mismatch - tampering suspected")
    audit_append(db, actor=actor, action="contract.version.download",
                 resource_type="contract_version", resource_id=str(v.id),
                 payload={"contract_id": str(contract_id)})
    db.commit()
    from fastapi.responses import Response
    return Response(content=data, media_type=v.mime_type or "application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{v.original_filename}"'})


@router.post("/{contract_id}/submit-for-review")
def submit_for_review(contract_id: str, db: Session = Depends(get_db),
                       actor: User = Depends(get_current_user)):
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    if actor.id != c.owner_id and actor.role not in {"admin", "legal"}:
        raise HTTPException(status_code=403, detail="Only the owner, legal, or admin may submit")
    if c.status not in {ContractStatus.DRAFT.value, ContractStatus.REJECTED.value}:
        raise HTTPException(status_code=400, detail=f"Cannot submit a contract in status {c.status}")
    # require at least one version
    has_version = db.query(ContractVersion).filter(ContractVersion.contract_id == c.id).first()
    if not has_version:
        raise HTTPException(status_code=400, detail="Upload a contract version first")

    workflow = select_workflow_for(db, c)
    if not workflow:
        # create default if none exists
        from app.services.workflow.engine import DEFAULT_WORKFLOW
        wf = ApprovalWorkflow(**DEFAULT_WORKFLOW)
        db.add(wf)
        db.flush()
        workflow = wf
    approvals = start_workflow(db, c, actor, workflow)
    audit_append(db, actor=actor, action="contract.submit_for_review", resource_type="contract",
                 resource_id=str(c.id), payload={"workflow_id": str(workflow.id),
                                                  "approvals_created": len(approvals)})
    db.commit()
    return {"contract_id": str(c.id), "workflow_id": str(workflow.id),
            "approvals": [{"id": str(a.id), "step": a.step_name, "role": a.required_role,
                            "assignee_id": str(a.assignee_id) if a.assignee_id else None,
                            "due_at": a.due_at.isoformat()} for a in approvals]}


@router.post("/{contract_id}/activate")
def activate_contract(contract_id: str, db: Session = Depends(get_db),
                       actor: User = Depends(get_current_user)):
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    if c.status != ContractStatus.APPROVED.value and actor.role != "admin":
        raise HTTPException(status_code=400, detail="Contract is not approved")
    c.status = ContractStatus.ACTIVE.value
    db.flush()
    audit_append(db, actor=actor, action="contract.activate", resource_type="contract",
                 resource_id=str(c.id))
    db.commit()
    return {"contract_id": str(c.id), "status": c.status}


@router.post("/{contract_id}/archive")
def archive_contract(contract_id: str, db: Session = Depends(get_db),
                      actor: User = Depends(get_current_user)):
    c = db.query(Contract).filter(Contract.id == contract_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="Contract not found")
    if actor.id != c.owner_id and actor.role not in {"admin", "legal", "compliance"}:
        raise HTTPException(status_code=403, detail="Not authorized")
    c.status = ContractStatus.ARCHIVED.value
    db.flush()
    audit_append(db, actor=actor, action="contract.archive", resource_type="contract",
                 resource_id=str(c.id))
    db.commit()
    return {"contract_id": str(c.id), "status": c.status}


@router.post("/{contract_id}/renew", response_model=ContractOut)
def renew_contract(contract_id: str, db: Session = Depends(get_db),
                    actor: User = Depends(get_current_user)):
    parent = db.query(Contract).filter(Contract.id == contract_id).first()
    if not parent:
        raise HTTPException(status_code=404, detail="Contract not found")
    if actor.id != parent.owner_id and actor.role not in {"admin", "legal", "manager"}:
        raise HTTPException(status_code=403, detail="Not authorized")
    new_contract = Contract(
        title=f"{parent.title} (Renewal)",
        contract_number=_gen_contract_number(),
        contract_type=parent.contract_type,
        counterparty=parent.counterparty,
        department=parent.department,
        value_amount=parent.value_amount,
        value_currency=parent.value_currency,
        effective_date=parent.expiration_date,
        expiration_date=None,
        auto_renew=parent.auto_renew,
        renewal_notice_days=parent.renewal_notice_days,
        description=parent.description,
        tags=parent.tags or [],
        template_id=parent.template_id,
        parent_contract_id=parent.id,
        owner_id=parent.owner_id,
        status=ContractStatus.DRAFT.value,
    )
    parent.status = ContractStatus.RENEWED.value
    db.add(new_contract)
    db.flush()
    audit_append(db, actor=actor, action="contract.renew", resource_type="contract",
                 resource_id=str(new_contract.id),
                 payload={"parent_contract_id": str(parent.id)})
    db.commit()
    db.refresh(new_contract)
    return new_contract


@router.post("/{contract_id}/amendments", response_model=ContractOut,
             status_code=status.HTTP_201_CREATED)
def create_amendment(contract_id: str, payload: ContractCreate,
                      db: Session = Depends(get_db),
                      actor: User = Depends(get_current_user)):
    parent = db.query(Contract).filter(Contract.id == contract_id).first()
    if not parent:
        raise HTTPException(status_code=404, detail="Contract not found")
    amendment = Contract(
        title=payload.title or f"Amendment to {parent.title}",
        contract_number=_gen_contract_number(),
        contract_type=parent.contract_type,
        counterparty=parent.counterparty,
        department=parent.department,
        value_amount=payload.value_amount if payload.value_amount is not None else parent.value_amount,
        value_currency=payload.value_currency or parent.value_currency,
        effective_date=payload.effective_date,
        expiration_date=payload.expiration_date or parent.expiration_date,
        auto_renew=parent.auto_renew,
        renewal_notice_days=parent.renewal_notice_days,
        description=payload.description,
        tags=payload.tags or parent.tags or [],
        parent_contract_id=parent.id,
        template_id=parent.template_id,
        owner_id=parent.owner_id,
        status=ContractStatus.DRAFT.value,
        is_amendment=True,
    )
    db.add(amendment)
    db.flush()
    audit_append(db, actor=actor, action="contract.amend", resource_type="contract",
                 resource_id=str(amendment.id),
                 payload={"parent_contract_id": str(parent.id)})
    db.commit()
    db.refresh(amendment)
    return amendment
