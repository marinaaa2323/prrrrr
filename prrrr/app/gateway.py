from app.models import ProviderRequest, ProviderResponse


class ProviderGateway:
    def __init__(self, provider):
        self.provider = provider

    async def generate(self, request: ProviderRequest) -> ProviderResponse:
        return await self.provider.generate(request)
