from app.models import ListingInput


class OrchestrationStub:
    """Reserved for P16: verification, context, prompt assembly and schema checks."""

    def prepare(self, listing: ListingInput) -> ListingInput:
        return listing
