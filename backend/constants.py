"""领域常量：文章分类枚举与“炒股百科”聚合分组。"""

from .seeds.knowledge import KNOWLEDGE_CATEGORY_LABELS

CATEGORY_LABELS = {
    "ashare": "A股深度分析",
    "usstock": "美股深度分析",
    **KNOWLEDGE_CATEGORY_LABELS,
}

# “炒股百科”聚合入口：kb 不是真实分类，只用于一次返回全部知识类文章
KNOWLEDGE_GROUPS = tuple(KNOWLEDGE_CATEGORY_LABELS)
