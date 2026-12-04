from fastapi import APIRouter
from fastapi.responses import JSONResponse

from backend import db
from backend.schemas import Health

router = APIRouter(prefix="/api/health", tags=["santé"])


@router.get("/live", response_model=Health)
def live():
    """Le processus répond. Utilisé par la liveness probe Kubernetes (ne dépend pas de la base)."""
    return Health(status="ok", database="non vérifiée")


@router.get("", response_model=Health, responses={503: {"model": Health}})
def ready():
    """L'API peut servir des données : la base répond. Utilisé par la readiness probe."""
    try:
        with db.open_connection() as conn:
            conn.execute("SELECT 1")
    except Exception:  # toute panne de connexion = pas prête
        return JSONResponse(status_code=503, content={"status": "degraded", "database": "unreachable"})
    return Health(status="ok", database="ok")
