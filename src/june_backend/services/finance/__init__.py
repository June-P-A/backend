from june_backend.services.finance.card import CardService
from june_backend.services.finance.category import CategoryService
from june_backend.services.finance.money_source import MoneySourceService
from june_backend.services.finance.report import ReportService
from june_backend.services.finance.transaction import TransactionService

card_service = CardService()
category_service = CategoryService()
money_source_service = MoneySourceService()
report_service = ReportService()
transaction_service = TransactionService()

__all__ = [
    "CardService",
    "CategoryService",
    "MoneySourceService",
    "ReportService",
    "TransactionService",
    "card_service",
    "category_service",
    "money_source_service",
    "report_service",
    "transaction_service",
]
