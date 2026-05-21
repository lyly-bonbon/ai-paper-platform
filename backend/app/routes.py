from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, JSONResponse
from sqlalchemy.orm import Session
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.exc import SQLAlchemyError
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
from datetime import datetime, timezone
import os

from .models import User, Paper, History
from .database import get_db
from .deps import get_current_user
from .spider import monthly_spider, daily_spider, download_arxiv_pdf, extract_text_from_pdf
from .analysis import content_analysis, keyword_suggest

router = APIRouter(tags=["api"])

# Whitelist of valid Paper columns; used to reject arbitrary field names from /query.
_PAPER_COLUMNS = {c.key for c in sa_inspect(Paper).columns}


def err(msg: str, status_code: int = 400) -> JSONResponse:
    """Error response shape the frontend reads as err.response.data.error."""
    return JSONResponse(status_code=status_code, content={"error": msg})


# ── Pydantic schemas ──────────────────────────────────────────────────────────

class CollectMonthlyRequest(BaseModel):
    year: int
    month: int


class CollectDailyRequest(BaseModel):
    year: int
    month: int
    day: int


class QueryRequest(BaseModel):
    fields: Optional[List[str]] = ["id"]
    limit: Optional[int] = 100
    where: Optional[Dict[str, Any]] = {}


class AssistReadRequest(BaseModel):
    arxiv_id: str


class RecommendRequest(BaseModel):
    keywords: str


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/collect/monthly")
def collect_monthly(
    data: CollectMonthlyRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = monthly_spider(data.year, data.month, db)
    return result


@router.post("/collect/daily")
def collect_daily(
    data: CollectDailyRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = daily_spider(data.year, data.month, data.day, db)
    return result


@router.post("/query")
def query_papers(
    data: QueryRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        requested_fields = data.fields or ["id"]
        fields = [f for f in requested_fields if f in _PAPER_COLUMNS] or ["id"]
        limit = min(data.limit or 100, 100)
        where_clause = data.where or {}

        for key in where_clause:
            if key not in _PAPER_COLUMNS:
                return err(f"Invalid filter field: {key}", 400)

        columns = [getattr(Paper, f) for f in fields]
        query = db.query(*columns)
        for key, value in where_clause.items():
            query = query.filter(getattr(Paper, key) == value)

        rows = query.limit(limit).all()
        return [dict(zip(fields, row)) for row in rows]
    except SQLAlchemyError as e:
        return err(f"DB Error: {str(e)}", 500)
    except Exception as e:
        return err(f"Server Error: {str(e)}", 500)


@router.post("/assist/read")
def assist_read(
    data: AssistReadRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    arxiv_id = data.arxiv_id

    download_info = download_arxiv_pdf(arxiv_id)
    if "error" in download_info:
        return err(download_info["error"], 400)

    pdf_path = download_info.get("pdf_path")
    if not pdf_path:
        return err("Extraction failed", 400)

    extracted_text = extract_text_from_pdf(pdf_path, 0, 10)
    if not extracted_text:
        return err("Extraction failed", 400)

    analysis = content_analysis(extracted_text)

    # Always log the read, even if the paper isn't in our local DB yet.
    paper = db.query(Paper).filter(Paper.id == arxiv_id).first()
    history = History(
        user_id=current_user.id,
        arxiv_id=arxiv_id,
        title=paper.title if paper else download_info.get("title", ""),
        like_num=paper.like_num if paper else 0,
        github_num=paper.github_num if paper else None,
        img_link=paper.img_link if paper else None,
        access_time=datetime.now(timezone.utc).replace(tzinfo=None),
    )
    db.add(history)
    db.commit()

    return {
        "pdf_url": download_info["pdf_url"],
        "analysis": analysis,
        "download_info": download_info,
    }


@router.post("/recommend")
def recommend(
    data: RecommendRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    result = keyword_suggest(data.keywords, db)
    return result


@router.get("/pdf/{filename:path}")
def serve_pdf(filename: str):
    pdf_dir = os.getenv("PDF_DIR", "./arxiv_pdfs")
    file_path = os.path.join(pdf_dir, filename)
    if not os.path.isfile(file_path):
        return err("File not found", 404)
    return FileResponse(file_path, media_type="application/pdf")


@router.get("/history")
def get_history(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    histories = (
        db.query(History)
        .filter(History.user_id == current_user.id)
        .order_by(History.access_time.desc())
        .limit(50)
        .all()
    )
    return [
        {
            "id": h.id,
            "arxiv_id": h.arxiv_id,
            "title": h.title,
            "like_num": h.like_num,
            "github_num": h.github_num,
            "img_link": h.img_link,
            "access_time": h.access_time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        for h in histories
    ]
