"""
rest_utils.py - Fonctions partagees par tous les services REST.
Fourni : vous n'avez pas besoin de reecrire cette logique.
"""
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException


class ApiError(Exception):
    """Erreur metier : levez-la, elle devient une reponse Problem Details.

        raise ApiError(404, "Rendez-vous introuvable", "Aucun rendez-vous 99")
    """
    def __init__(self, status, title, detail=None):
        self.status, self.title, self.detail = status, title, detail


def problem(status, title, detail=None, **extra):
    """Construit une reponse d'erreur au format RFC 9457 (Problem Details)."""
    body = {"type": "about:blank", "title": title, "status": status}
    if detail:
        body["detail"] = detail
    body.update(extra)
    return JSONResponse(body, status_code=status,
                        media_type="application/problem+json")


def install_error_handlers(app: FastAPI):
    """A appeler une fois : toutes les erreurs deviennent Problem Details."""

    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError):
        return problem(exc.status, exc.title, exc.detail)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException):
        return problem(exc.status_code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError):
        errors = [{"field": ".".join(str(p) for p in e["loc"][1:]),
                   "message": e["msg"]} for e in exc.errors()]
        return problem(422, "Donnees invalides",
                       "La requete ne respecte pas le schema attendu",
                       errors=errors)


def bearer_token(authorization):
    """Extrait le jeton de l'en-tete 'Authorization: Bearer <jeton>'."""
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token else None


def current_user(request: Request):
    """Identite de l'appelant, injectee par le Gateway apres validation.

    Renvoie {'id': int, 'role': str}. Leve ApiError(401) si l'appel n'est
    pas passe par le Gateway (en-tetes absents).
    """
    user_id = request.headers.get("x-user-id")
    role = request.headers.get("x-user-role")
    if not user_id or not role:
        raise ApiError(401, "Non authentifie",
                       "Appel direct sans passer par le Gateway")
    return {"id": int(user_id), "role": role}


def hal(resource: dict, **links):
    """Ajoute un bloc _links (HAL) a une ressource.

    Chaque lien est soit un href (str), soit un tuple (href, methode) :
        hal({"id": 7, "status": "scheduled"},
        self="/api/appointments/7",
        cancel=("/api/appointments/7", "DELETE"))
    """
    out = dict(resource)
    out["_links"] = {}
    for rel, target in links.items():
        if isinstance(target, tuple):
            out["_links"][rel] = {"href": target[0], "method": target[1]}
        else:
            out["_links"][rel] = {"href": target}
    return out
