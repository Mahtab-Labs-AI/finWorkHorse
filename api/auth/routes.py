"""The sign-in endpoints. Each names its own check, because some must work while signed out."""

from fastapi import APIRouter, Request, Response

from api.auth.session import COOKIE, CurrentSession
from api.schemas.session import SessionInfo

router = APIRouter(prefix="/api/v1/auth")


@router.get("/session")
def session_info(session: CurrentSession, response: Response) -> SessionInfo:
    """Whether and how this browser is signed in. 401 when it isn't."""
    response.headers["Cache-Control"] = "no-store"
    return SessionInfo(
        provider=session.provider,
        amr=list(session.amr),
        mfa_reported="mfa" in session.amr,
        csrf_token=session.csrf_token,
    )


@router.post("/sign-out", status_code=204)
def sign_out(_session: CurrentSession, request: Request, response: Response) -> None:
    """End this browser's session at once. The provider's own session is left alone."""
    request.app.state.sessions.delete(request.cookies[COOKIE])
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
