"""研报 / 收藏的数据访问层：只负责 SQL 与行结构，不处理业务规则。"""

from __future__ import annotations

import json
from typing import Any

from ..constants import CATEGORY_LABELS, KNOWLEDGE_GROUPS
from ..db.engine import session


def _row_to_article(row: dict[str, Any], with_content: bool = True) -> dict[str, Any]:
    article = {
        "id": row["id"],
        "category": row["category"],
        "categoryLabel": CATEGORY_LABELS.get(row["category"], row["category"]),
        "title": row["title"],
        "summary": row["summary"],
        "tags": json.loads(row["tags"] or "[]"),
        "date": str(row["date"]),
        "readTime": row["read_time"],
        "isCustom": bool(row["is_custom"]),
        "isSaved": bool(row["is_saved"]) if "is_saved" in row else False,
    }
    if with_content:
        article["content"] = row["content"]
    return article


def list_articles(category: str = "all", keyword: str = "") -> tuple[list[dict[str, Any]], int]:
    sql = """
        SELECT a.id, a.category, a.title, a.summary, a.tags, a.`date`, a.read_time, a.is_custom,
               CASE WHEN f.article_id IS NULL THEN 0 ELSE 1 END AS is_saved
        FROM articles a
        LEFT JOIN favorites f ON f.article_id = a.id
        WHERE 1 = 1
    """
    params: list[Any] = []
    if category == "saved":
        sql += " AND f.article_id IS NOT NULL"
    elif category == "kb":
        placeholders = ", ".join("?" for _ in KNOWLEDGE_GROUPS)
        sql += f" AND a.category IN ({placeholders})"
        params.extend(KNOWLEDGE_GROUPS)
    elif category in CATEGORY_LABELS:
        sql += " AND a.category = ?"
        params.append(category)

    if keyword:
        like = f"%{keyword}%"
        sql += " AND (a.title LIKE ? OR a.summary LIKE ? OR a.tags LIKE ? OR a.content LIKE ?)"
        params.extend([like, like, like, like])

    sql += " ORDER BY a.`date` DESC, a.id DESC"

    with session() as db:
        rows = db.query(sql, tuple(params))
        saved_count = db.query_one("SELECT COUNT(*) AS total FROM favorites")["total"]

    return [_row_to_article(row, with_content=False) for row in rows], int(saved_count)


def category_counts() -> dict[str, int]:
    """各分类文章数，供前端“知识体系”卡片展示。"""
    with session() as db:
        rows = db.query("SELECT category, COUNT(*) AS total FROM articles GROUP BY category")
    return {row["category"]: int(row["total"]) for row in rows}


def get_article(article_id: int) -> dict[str, Any] | None:
    with session() as db:
        row = db.query_one(
            """SELECT a.*, CASE WHEN f.article_id IS NULL THEN 0 ELSE 1 END AS is_saved
               FROM articles a
               LEFT JOIN favorites f ON f.article_id = a.id
               WHERE a.id = ?""",
            (article_id,),
        )
    return _row_to_article(row) if row else None


def create_custom_article(
    category: str,
    title: str,
    summary: str,
    content_html: str,
    tags: list[str],
    day: str,
    read_time: str,
) -> int:
    with session() as db:
        return db.execute_insert(
            """INSERT INTO articles (category, title, summary, content, tags, `date`, read_time, is_custom)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1)""",
            (
                category,
                title,
                summary,
                content_html,
                json.dumps(tags, ensure_ascii=False),
                day,
                read_time,
            ),
        )


def delete_custom_article(article_id: int) -> bool:
    """仅允许删除用户自建笔记。"""
    with session() as db:
        affected = db.execute(
            "DELETE FROM articles WHERE id = ? AND is_custom = 1", (article_id,)
        )
        if affected > 0:
            db.execute("DELETE FROM favorites WHERE article_id = ?", (article_id,))
    return affected > 0


def toggle_favorite(article_id: int) -> bool:
    with session() as db:
        exists = db.query_one(
            "SELECT article_id FROM favorites WHERE article_id = ?", (article_id,)
        )
        if exists:
            db.execute("DELETE FROM favorites WHERE article_id = ?", (article_id,))
            return False
        db.execute("INSERT INTO favorites (article_id) VALUES (?)", (article_id,))
        return True
