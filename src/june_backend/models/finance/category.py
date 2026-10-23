from pydantic import Field
from pymongo import IndexModel

from june_backend.models.finance.base import FinanceDocument
from june_backend.models.finance.enums import CategoryType


class Category(FinanceDocument):
    """Groups transactions for reports, e.g. Salary (income) or Food (expense)."""

    name: str = Field(min_length=1, max_length=80)
    category_type: CategoryType
    description: str | None = None
    is_active: bool = True

    class Settings:
        name = "categories"
        indexes = [
            IndexModel([("name", 1), ("category_type", 1)], unique=True, name="uq_name_category_type"),
        ]
