from app.models import ProviderError
from app.providers.base import BaseProvider


class OpenAICompatProvider(BaseProvider):
    name = "openai_compat"

    def __init__(self, model: str):
        self.model = model

    async def generate(self, request):
        raise ProviderError(
            "not_implemented",
            "Справжній провайдер ще не реалізований",
            False,
        )
