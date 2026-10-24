from fastapi import APIRouter

from june_backend.routes.finance.card import router as card_router
from june_backend.routes.finance.category import router as category_router
from june_backend.routes.finance.money_source import router as money_source_router
from june_backend.routes.finance.report import router as report_router
from june_backend.routes.finance.transaction import router as transaction_router

router = APIRouter()
router.include_router(money_source_router)
router.include_router(card_router)
router.include_router(category_router)
# Report paths live under /transactions and must be matched before `/transactions/{id}`.
router.include_router(report_router)
router.include_router(transaction_router)
