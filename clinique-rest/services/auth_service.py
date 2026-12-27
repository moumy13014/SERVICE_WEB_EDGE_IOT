"""
auth_service.py - AuthService REST (port 8081).

POST /auth/login    : verifie les identifiants et emet un jeton (2 heures)
GET  /auth/validate : appele par le Gateway pour connaitre l'appelant
"""
from fastapi import FastAPI, Request
from pydantic import BaseModel

from common.rest_utils import ApiError, bearer_token, install_error_handlers, problem
from database.models import SessionLocal, SessionToken, User

app = FastAPI(title="AuthService", redirect_slashes=False)
install_error_handlers(app)


@app.exception_handler(Exception)
async def erreur_interne(request: Request, exc: Exception):
    # rest_utils ne couvre pas les bugs : sans ceci, un 500 sort en texte brut
    return problem(500, "Erreur interne", "Le service a rencontre un probleme")


class LoginRequest(BaseModel):          # valide le JSON recu (422 sinon)
    username: str
    password: str


def find_user_by_username(db, username):
    return db.query(User).filter_by(username=username).first()


def find_valid_token(db, token):
    session = db.query(SessionToken).filter_by(token=token).first()
    if session is None or not session.is_valid():
        return None
    return session


@app.post("/auth/login",
          responses={401: {"description": "Identifiants invalides"}})
def login(credentials: LoginRequest):
    """Verifie les identifiants et renvoie un jeton valable 2 heures."""
    with SessionLocal() as db:
        user = find_user_by_username(db, credentials.username)
        # bcrypt recent plante au-dela de 72 octets : on repond comme
        # pour un mauvais mot de passe, sans erreur 500
        trop_long = len(credentials.password.encode("utf-8")) > 72
        if user is None or trop_long or not user.check_password(credentials.password):
            raise ApiError(401, "Identifiants invalides")

        token = SessionToken.create_token(user.id)
        # Correction n° 5 : l'enonce creait le jeton sans l'enregistrer,
        # il etait donc inconnu a la demande suivante
        db.add(token)
        db.commit()
        return {
            "token": token.token,
            "userId": user.id,
            "role": user.role,
            "firstName": user.first_name,
            "lastName": user.last_name,
        }


@app.get("/auth/validate",
         responses={401: {"description": "Jeton absent, invalide ou expire"}})
def validate(request: Request):
    """Lit le jeton Bearer et renvoie l'identite de son proprietaire."""
    token = bearer_token(request.headers.get("authorization"))
    with SessionLocal() as db:
        session = find_valid_token(db, token) if token else None
        if session is None:
            raise ApiError(401, "Jeton invalide ou expire")
        return {"userId": session.user_id, "role": session.user.role}
