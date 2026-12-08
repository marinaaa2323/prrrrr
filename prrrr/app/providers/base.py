from abc import ABC, abstractmethod

from app.models import ProviderRequest, ProviderResponse


class BaseProvider(ABC):
    name = "base"
    model = "unknown"

    @abstractmethod
    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        """Return a provider response or raise ProviderError."""
        raise NotImplementedError
