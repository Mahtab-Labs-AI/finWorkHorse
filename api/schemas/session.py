"""What the web app learns about the sign-in. Never an email, a subject or a provider token."""

from pydantic import BaseModel, Field


class SessionInfo(BaseModel):
    provider: str = Field(description="The configured name of the sign-in provider.")
    amr: list[str] = Field(description="Authentication methods, if the provider reported any.")
    mfa_reported: bool = Field(description="False also when the provider doesn't say.")
    csrf_token: str = Field(description="Send as X-CSRF-Token with every POST, PUT, PATCH, DELETE.")
    idle_seconds: int = Field(
        description="Without another request, the session ends after this many seconds, or after"
        " seconds_left if that is less. Every request that needs the session starts it again."
    )
    seconds_left: int = Field(
        description="The session ends after this many seconds at the latest. No request extends it."
    )


class ProviderList(BaseModel):
    providers: list[str] = Field(description="Names for `/api/v1/auth/{provider}/sign-in`.")
