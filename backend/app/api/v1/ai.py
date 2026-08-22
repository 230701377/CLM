from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.db.session import get_db
from app.api.deps import get_current_user
from app.models.models import (
    User, Contract, ContractVersion, Clause, RiskFinding, ContractMetadata,
    ContractTemplate, Obligation,
)
from app.schemas.schemas import (
    AnalysisOut, ClauseOut, RiskOut, VersionDiffOut
)
from app.services.parser import parse_document
from app.services.ai.clauses import extract_clauses, classify_clauses_batch
from app.services.ai.embeddings import encode, fit_corpus
from app.services.ai.risk import detect_risks, overall_risk_score
from app.services.ai.llm import summarize_heuristic, extract_metadata_heuristic
from app.services.ai.compare import compare_versions
from app.services.obligations import extract_obligations_from_clauses
from app.services.storage import get_storage, sha256_bytes
from app.services.audit.chain import append as audit_append

router = APIRouter(prefix="/ai", tags=["ai"])


def _user_can_view(user: User, contract: Contract) -> bool:
    if user.role == "admin":
        return True
    if user.role == "requester":
        return contract.owner_id == user.id
    return user.role in {"legal", "finance", "manager", "compliance", "executive"}


@router.post("/analyze/{contract_id}/{version_id}", response_model=AnalysisOut)
def analyze_version(contract_id: str, version_id: str, db: Session = Depends(get_db),
                     actor: User = Depends(get_current_user)):
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")
    if not _user_can_view(actor, contract):
        raise HTTPException(status_code=403, detail="Not authorized")
    version = db.query(ContractVersion).filter(
        ContractVersion.id == version_id,
        ContractVersion.contract_id == contract_id
    ).first()
    if not version:
        raise HTTPException(status_code=404, detail="Version not found")

    # 1. Get the parsed text. Re-parse if content_text is missing.
    storage = get_storage()
    text = version.content_text or ""
    page_text = []
    if not text and version.storage_key and storage.exists(version.storage_key):
        data = storage.get(version.storage_key)
        text, _, page_text, _ = parse_document(version.original_filename or "file", data)
        version.content_text = text
        db.flush()

    # If we still don't have page_text but have full text, treat as single page
    if not page_text and text:
        page_text = [(1, text)]

    # 2. Clause extraction
    raw_clauses = extract_clauses(page_text)
    classifications = classify_clauses_batch(raw_clauses)

    # 3. Embed clauses (for RAG) and persist
    db.query(Clause).filter(Clause.version_id == version.id).delete()
    db.flush()

    clause_records = []
    for raw, (cat, conf) in zip(raw_clauses, classifications):
        emb = encode([raw["body"]])[0]
        c = Clause(
            contract_id=contract.id,
            version_id=version.id,
            clause_number=raw.get("clause_number"),
            heading=raw.get("heading"),
            body=raw["body"],
            category=cat,
            confidence=float(conf),
            page_number=raw.get("page_number"),
            start_offset=raw.get("start_offset"),
            end_offset=raw.get("end_offset"),
        )
        c.embedding = emb.tolist()
        db.add(c)
        clause_records.append(c)
    db.flush()

    # Version embedding = mean of clause embeddings
    if clause_records:
        embs = [c.embedding for c in clause_records if c.embedding is not None]
        if embs:
            import numpy as np
            mean = np.mean(np.array(embs, dtype=np.float32), axis=0)
            norm = np.linalg.norm(mean)
            if norm > 0:
                mean = mean / norm
            version.embedding = mean.astype(np.float32).tolist()
            db.flush()

    # 4. Metadata extraction
    md = extract_metadata_heuristic(text)
    cm = db.query(ContractMetadata).filter(ContractMetadata.contract_id == contract.id).first()
    if not cm:
        cm = ContractMetadata(contract_id=contract.id)
        db.add(cm)
    for k, v in md.items():
        if hasattr(cm, k) and v:
            setattr(cm, k, v)
    cm.extracted_at = datetime.now(timezone.utc)
    db.flush()

    # 5. Risk detection (hybrid)
    clause_dicts = [
        {"clause_number": c.clause_number, "heading": c.heading, "body": c.body,
         "page_number": c.page_number, "risk_level": c.risk_level}
        for c in clause_records
    ]
    hits = detect_risks(clause_dicts)
    db.query(RiskFinding).filter(RiskFinding.version_id == version.id).delete()
    for h in hits:
        rec = RiskFinding(
            contract_id=contract.id,
            version_id=version.id,
            clause_id=None,
            finding_type=h.finding_type,
            severity=h.severity,
            score_rule=round(h.score_rule, 3),
            score_nlp=round(h.score_nlp, 3),
            score_llm=round(h.score_llm, 3),
            score_total=round(h.score_total, 3),
            title=h.title,
            description=h.description,
            evidence=h.evidence,
            recommendation=h.recommendation,
            source_excerpt=h.source_excerpt,
            source_page=h.source_page,
        )
        # link to a clause by simple heading/page match
        for c in clause_records:
            if (c.page_number == h.source_page) and (
                h.source_excerpt and c.body[:120] and h.source_excerpt[:80] in c.body
            ):
                rec.clause_id = c.id
                break
        db.add(rec)
    db.flush()

    risk_score, risk_level = overall_risk_score(hits)
    contract.risk_score = risk_score
    contract.risk_level = risk_level
    db.flush()

    # 6. Summarize (store on version for change summary if first)
    summary = summarize_heuristic(text, max_sentences=5)
    if not version.change_summary:
        version.change_summary = summary

    # 7. Missing clause detection (vs template if one chosen)
    missing = []
    if contract.template_id:
        tpl = db.query(ContractTemplate).filter(ContractTemplate.id == contract.template_id).first()
        if tpl:
            required = set(tpl.required_clauses or [])
            have = {c.category for c in clause_records if c.category}
            for r in required - have:
                missing.append({"category": r, "reason": "Required by template but not detected."})
            recommended = set(tpl.recommended_clauses or [])
            for r in recommended - have:
                missing.append({"category": r, "reason": "Recommended by template but not detected."})

    # 8. Obligations extraction
    obligations = extract_obligations_from_clauses(clause_records)
    # persist obligations (idempotent: replace for version)
    db.query(Obligation).filter(Obligation.contract_id == contract.id).delete()
    for ob in obligations:
        o = Obligation(
            contract_id=contract.id,
            title=ob["title"][:200],
            description=ob["description"],
            responsible_role="legal" if ob.get("category") in {"indemnification", "compliance"} else None,
            priority=ob["priority"],
            source_clause_id=ob.get("source_clause_id"),
        )
        db.add(o)
    db.flush()

    audit_append(db, actor=actor, action="contract.analyze", resource_type="contract_version",
                 resource_id=str(version.id),
                 payload={"clauses": len(clause_records), "risks": len(hits),
                          "risk_score": risk_score, "obligations": len(obligations)})
    db.commit()

    return AnalysisOut(
        contract_id=str(contract.id),
        version_id=str(version.id),
        status="complete",
        summary=summary,
        metadata={
            "effective_date_text": md.get("effective_date"),
            "expiration_date_text": md.get("expiration_date"),
            "governing_law": md.get("governing_law"),
            "payment_terms": md.get("payment_terms"),
            "termination_notice_days": md.get("termination_notice_days"),
            "page_count": version.page_count,
        },
        clauses=[ClauseOut.model_validate(c) for c in clause_records],
        risks=[
            RiskOut(
                id=str(r.id), contract_id=str(r.contract_id), version_id=str(r.version_id),
                clause_id=str(r.clause_id) if r.clause_id else None,
                finding_type=r.finding_type, severity=r.severity,
                score_rule=r.score_rule, score_nlp=r.score_nlp, score_llm=r.score_llm,
                score_total=r.score_total, title=r.title, description=r.description,
                evidence=r.evidence, recommendation=r.recommendation,
                source_excerpt=r.source_excerpt, source_page=r.source_page,
                created_at=r.created_at,
            )
            for r in db.query(RiskFinding).filter(RiskFinding.version_id == version.id).all()
        ],
        risk_score=risk_score,
        risk_level=risk_level,
        missing_clauses=missing,
        template_deviation=[],
        obligations=obligations,
        version_comparison=None,
    )


@router.get("/compare/{contract_id}", response_model=VersionDiffOut)
def compare_contract_versions(
    contract_id: str,
    from_version: int = Query(...),
    to_version: int = Query(...),
    db: Session = Depends(get_db),
    actor: User = Depends(get_current_user),
):
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(status_code=404, detail="Contract not found")
    if not _user_can_view(actor, contract):
        raise HTTPException(status_code=403, detail="Not authorized")
    v1 = db.query(ContractVersion).filter(
        ContractVersion.contract_id == contract_id,
        ContractVersion.version_number == from_version
    ).first()
    v2 = db.query(ContractVersion).filter(
        ContractVersion.contract_id == contract_id,
        ContractVersion.version_number == to_version
    ).first()
    if not v1 or not v2:
        raise HTTPException(status_code=404, detail="One or both versions not found")

    c1 = db.query(Clause).filter(Clause.version_id == v1.id).all()
    c2 = db.query(Clause).filter(Clause.version_id == v2.id).all()
    d1 = [{"clause_number": c.clause_number, "heading": c.heading, "body": c.body,
           "page_number": c.page_number, "risk_level": c.risk_level} for c in c1]
    d2 = [{"clause_number": c.clause_number, "heading": c.heading, "body": c.body,
           "page_number": c.page_number, "risk_level": c.risk_level} for c in c2]
    diff = compare_versions(d1, d2)
    # risk delta from persisted findings
    from app.models.models import RiskFinding
    r1 = db.query(RiskFinding).filter(RiskFinding.version_id == v1.id).all()
    r2 = db.query(RiskFinding).filter(RiskFinding.version_id == v2.id).all()
    s1 = sum(f.score_total for f in r1)
    s2 = sum(f.score_total for f in r2)
    diff["risk_delta"] = round(s2 - s1, 2)
    return VersionDiffOut(**diff)


@router.get("/clauses/{contract_id}", response_model=List[ClauseOut])
def list_clauses(contract_id: str, version_id: Optional[str] = None,
                  db: Session = Depends(get_db),
                  actor: User = Depends(get_current_user)):
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract or not _user_can_view(actor, contract):
        raise HTTPException(status_code=403, detail="Not authorized")
    q = db.query(Clause).filter(Clause.contract_id == contract_id)
    if version_id:
        q = q.filter(Clause.version_id == version_id)
    return q.order_by(Clause.page_number.asc(), Clause.id.asc()).all()


@router.get("/risks/{contract_id}", response_model=List[RiskOut])
def list_risks(contract_id: str, version_id: Optional[str] = None,
                db: Session = Depends(get_db),
                actor: User = Depends(get_current_user)):
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract or not _user_can_view(actor, contract):
        raise HTTPException(status_code=403, detail="Not authorized")
    q = db.query(RiskFinding).filter(RiskFinding.contract_id == contract_id)
    if version_id:
        q = q.filter(RiskFinding.version_id == version_id)
    return q.order_by(RiskFinding.score_total.desc()).all()
