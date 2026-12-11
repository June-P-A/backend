from june_backend.models.calendar_alert import CalendarAlert
from june_backend.models.finance import DOCUMENT_MODELS as FINANCE_MODELS
from june_backend.models.google_credential import GoogleCredential, GoogleLogin
from june_backend.models.llm import AgentModel, LLMModel
from june_backend.models.note import Note
from june_backend.models.reminder import Reminder
from june_backend.models.telegram_state import TelegramState
from june_backend.models.thread import Thread

DOCUMENT_MODELS = [
    *FINANCE_MODELS, Thread, LLMModel, AgentModel, Note, Reminder, GoogleCredential, GoogleLogin, TelegramState,
    CalendarAlert,
]
