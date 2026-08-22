from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.db.session import get_db
from app.api.deps import get_current_user
from app.models.models import User
from app.schemas.schemas import QARequest, QAResponse
from app.services.ai.rag import answer_question
from app.services.audit.chain import append as audit_append

router = APIRouter(prefix="/qa", tags=["qa"])


@router.post("/ask", response_model=QAResponse)
def ask(payload: QARequest, db: Session = Depends(get_db),
         actor: User = Depends(get_current_user)):
    if not payload.question or len(payload.question.strip()) < 3:
        raise HTTPException(status_code=400, detail="Question is too short")
    res = answer_question(db, actor, payload.question,
                           contract_ids=payload.contract_ids,
                           top_k=payload.top_k or 5)
    audit_append(db, actor=actor, action="qa.ask", payload={
        "question": payload.question[:200],
        "contract_ids": payload.contract_ids,
        "sources_count": len(res["sources"]),
    })
    db.commit()
    return res


@router.get("/sessions")
def list_sessions(db: Session = Depends(get_db),
                   actor: User = Depends(get_current_user)):
    from app.models.models import QASession
    return db.query(QASession).filter(QASession.user_id == actor.id)\
        .order_by(QASession.created_at.desc()).limit(50).all()
