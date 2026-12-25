"""研报 / 复盘笔记相关接口（接口层）：只做参数校验与响应组装。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from .constants import CATEGORY_LABELS
from .services import article_service

router = APIRouter()


class ArticleCreate(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=300)
    content: str = Field(min_length=1, max_length=20000)
    category: str
    tags: list[str] = Field(default_factory=list)


@router.get("")
def list_articles(
    category: str = Query("all", description="all / ashare / usstock / kb / 知识分类 / saved"),
    keyword: str = Query("", description="标题、摘要、标签、正文的模糊搜索"),
):
    if category not in {"all", "saved", "kb", *CATEGORY_LABELS}:
        raise HTTPException(status_code=400, detail=f"不支持的分类：{category}")

    items, saved_count = article_service.list_articles(category, keyword.strip())
    return {
        "items": items,
        "total": len(items),
        "savedCount": saved_count,
        "category": category,
        "keyword": keyword.strip(),
        "categoryCounts": article_service.category_counts(),
    }


@router.get("/{article_id}")
def get_article(article_id: int):
    article = article_service.get_article(article_id)
    if article is None:
        raise HTTPException(status_code=404, detail="文章不存在")
    return article


@router.post("", status_code=201)
def create_article(payload: ArticleCreate):
    if payload.category not in CATEGORY_LABELS:
        raise HTTPException(
            status_code=422,
            detail="category 需为 " + " / ".join(CATEGORY_LABELS) + " 之一",
        )
    return article_service.create_article(payload.model_dump())


@router.delete("/{article_id}")
def delete_article(article_id: int):
    if not article_service.delete_article(article_id):
        raise HTTPException(status_code=404, detail="该笔记不存在或不是自建笔记，无法删除")
    return {"deleted": article_id}


@router.post("/{article_id}/favorite")
def toggle_favorite(article_id: int):
    if article_service.get_article(article_id) is None:
        raise HTTPException(status_code=404, detail="文章不存在")
    return {"id": article_id, "saved": article_service.toggle_favorite(article_id)}
