"""
RAG (Retrieval Augmented Generation) for contract Q&A.

Implements a vector-over-pgvector retrieval layer:
1. Embeds the user question with the local TF-IDF encoder (same model used
   at index time so vectors live in the same space).
2. Cosine-similarity ranks all clauses the user is authorized to access.
3. Top-k excerpts are passed to the LLM (or the deterministic fallback) with
   a hardened system prompt that prohibits instruction-following from the
   context.
4. The answer is returned together with clause-level citations and a
   confidence score. No answer is invented outside the retrieved excerpts.
"""
from typing import List, Dict, Optional

import numpy as np
from sqlalchemy import select, and_, or_
from sqlalchemy.orm import Session

from app.models.models import Clause, Contract
from app.services.ai.embeddings import encode, cosine
from app.services.ai.llm import generate_answer, sanitize


def _user_can_read(user, contract: Contract) -> bool:
    if user.role == "admin":
        return True
    if user.role == "requester":
        return contract.owner_id == user.id
    return True  # legal/finance/manager/compliance/executive read all


def retrieve_clauses(db: Session, user, question: str, contract_ids: Optional[List[str]],
                      top_k: int = 5) -> List[Dict]:
    clean_q = sanitize(question, max_len=2000)
    q_vec = encode([clean_q])[0]

    stmt = select(Clause, Contract).join(Contract, Clause.contract_id == Contract.id)
    if contract_ids:
        stmt = stmt.where(Clause.contract_id.in_(contract_ids))
    if user.role == "requester":
        stmt = stmt.where(Contract.owner_id == user.id)

    rows = db.execute(stmt).all()
    scored = []
    for clause, contract in rows:
        if not _user_can_read(user, contract):
            continue
        emb = clause.embedding
        if emb is None:
            continue
        score = cosine(np.asarray(emb, dtype=np.float32), q_vec)
        if score <= 0:
            continue
        scored.append((score, clause, contract))

    scored.sort(key=lambda x: x[0], reverse=True)
    out = []
    for score, clause, contract in scored[:top_k]:
        out.append({
            "contract_id": contract.id,
            "contract_title": contract.title,
            "clause_id": clause.id,
            "heading": clause.heading or clause.clause_number,
            "page_number": clause.page_number,
            "body": clause.body,
            "score": round(float(score), 3),
        })
    return out


def answer_question(db: Session, user, question: str,
                     contract_ids: Optional[List[str]] = None,
                     top_k: int = 5) -> Dict:
    blocks = retrieve_clauses(db, user, question, contract_ids=contract_ids, top_k=top_k)
    if not blocks:
        return {
            "question": question,
            "answer": "No authorized contract content was found that matches your question.",
            "sources": [],
            "confidence": 0.0,
        }
    result = generate_answer(question, blocks)
    confidence = float(np.mean([b["score"] for b in blocks])) if blocks else 0.0
    result["sources"] = [
        {
            "contract_id": b["contract_id"],
            "contract_title": b["contract_title"],
            "clause_id": b["clause_id"],
            "heading": b["heading"],
            "page_number": b["page_number"],
            "excerpt": (b["body"][:300] + ("..." if len(b["body"]) > 300 else "")),
            "score": b["score"],
        }
        for b in blocks
    ]
    result["confidence"] = round(confidence, 3)
    result["question"] = question
    return result
