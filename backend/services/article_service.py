"""研报业务规则：纯文本转 HTML、标签清洗、阅读时长估算与收藏开关。"""

from __future__ import annotations

import html
import math
from datetime import date
from typing import Any

from ..repositories import articles_repo


def list_articles(category: str, keyword: str) -> tuple[list[dict[str, Any]], int]:
    return articles_repo.list_articles(category, keyword)


def category_counts() -> dict[str, int]:
    return articles_repo.category_counts()


def get_article(article_id: int) -> dict[str, Any] | None:
    return articles_repo.get_article(article_id)


def _to_html(plain_text: str) -> str:
    paragraphs = []
    for line in plain_text.splitlines():
        text = line.strip()
        if text:
            paragraphs.append(f"<p>{html.escape(text)}</p>")
    return "".join(paragraphs) or "<p></p>"


def create_article(payload: dict[str, Any]) -> dict[str, Any]:
    content = payload["content"]
    tags = [tag.strip() for tag in payload.get("tags", []) if tag.strip()] or ["复盘笔记"]
    read_minutes = max(1, math.ceil(len(content) / 300))

    article_id = articles_repo.create_custom_article(
        category=payload["category"],
        title=payload["title"].strip(),
        summary=payload["summary"].strip(),
        content_html=_to_html(content),
        tags=tags,
        day=date.today().isoformat(),
        read_time=f"{read_minutes} 分钟",
    )
    article = articles_repo.get_article(article_id)
    assert article is not None
    return article


def delete_article(article_id: int) -> bool:
    return articles_repo.delete_custom_article(article_id)


def toggle_favorite(article_id: int) -> bool:
    return articles_repo.toggle_favorite(article_id)
