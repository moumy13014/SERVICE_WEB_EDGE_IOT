"""
gateway.py - Gateway REST (port 8080), point d'entree unique.

1. extrait le jeton Bearer et le fait valider par AuthService ;
2. choisit le service selon le debut de l'URI (/api/appointments...) ;
3. relaie la requete avec des en-tetes reconstruits (X-User-Id, X-User-Role) ;
4. rend la reponse du service telle quelle.
"""
import httpx
from fastapi import FastAPI, Request, Response

from common.rest_utils import ApiError, bearer_token, install_error_handlers, problem

app = FastAPI(title="Gateway REST")
# Correction n° 2 : sans cet appel, "/foo" repondait {"detail": "Not Found"},
# hors du format Problem Details
install_error_handlers(app)


@app.exception_handler(Exception)
async def erreur_interne(request: Request, exc: Exception):
    # rest_utils ne couvre pas les bugs : sans ceci, un 500 sort en texte brut
    return problem(500, "Erreur interne", "Le service a rencontre un probleme")


# 127.0.0.1 plutot que localhost : c'est l'adresse ou uvicorn ecoute
SERVICES = {
    "auth": "http://127.0.0.1:8081",
    "billing": "http://127.0.0.1:8082",
    "appointments": "http://127.0.0.1:8083",
    "patients": "http://127.0.0.1:8084",     # PatientService (optionnel)
    "records": "http://127.0.0.1:8085",      # MedicalRecordService (optionnel)
}

# prefixe public (cote client) -> service interne
ROUTES = {
    "/api/auth": "auth",
    "/api/invoices": "billing",
    "/api/appointments": "appointments",
    "/api/patients": "patients",
    "/api/records": "records",
}

# routes accessibles sans jeton
PUBLIC = {("POST", "/api/auth/login")}


@app.api_route("/api/{path:path}",
               methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def gateway(path: str, request: Request):
    full = "/api/" + path
    user = None
    token = None

    # 1. Authentification (sauf routes publiques)
    if (request.method, full) not in PUBLIC:
        token = bearer_token(request.headers.get("authorization"))
        user = await validate_token(token) if token else None
        if user is None:
            return problem(401, "Non authentifie",
                           "Jeton absent, invalide ou expire")

    # 2. Routage par prefixe d'URI
    service = next((s for prefix, s in ROUTES.items()
                    if full == prefix or full.startswith(prefix + "/")), None)
    if service is None:
        return problem(404, "Ressource inconnue", f"Aucune route pour {full}")

    # 3. Relayer la requete (en-tetes reconstruits : jamais ceux du client)
    headers = {"Content-Type": request.headers.get("content-type",
                                                   "application/json")}
    if user:
        headers["X-User-Id"] = str(user["userId"])
        headers["X-User-Role"] = user["role"]
        # Correction n° 1 : le jeton n'etait jamais transmis, donc
        # GET /api/auth/validate repondait toujours 401
        if service == "auth":            # validate lit le jeton lui-meme
            headers["Authorization"] = f"Bearer {token}"

    r = await appeler(service, request.method, full[len("/api"):],
                      params=request.query_params, content=await request.body(),
                      headers=headers)

    out = {}
    if "location" in r.headers:
        out["Location"] = r.headers["location"]
    return Response(content=r.content, status_code=r.status_code,
                    media_type=r.headers.get("content-type"), headers=out)


async def appeler(service, methode, chemin, **options):
    """Appelle un service interne. Service arrete ou trop lent : 503."""
    # Correction n° 3 : un service arrete faisait planter le Gateway (500)
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            return await client.request(methode, SERVICES[service] + chemin,
                                        **options)
    except httpx.RequestError:
        raise ApiError(503, "Service indisponible",
                       f"Le service {service} ne repond pas")


async def validate_token(token):
    """Appelle AuthService : renvoie {'userId':..., 'role':...} ou None."""
    r = await appeler("auth", "GET", "/auth/validate",
                      headers={"Authorization": f"Bearer {token}"})
    if r.status_code == 200:
        return r.json()
    # Correction n° 4 : seule une reponse 401 veut dire "mauvais jeton" ;
    # toute autre erreur d'AuthService est une panne, pas la faute du client
    if r.status_code == 401:
        return None
    raise ApiError(503, "Service indisponible",
                   "AuthService n'a pas pu valider le jeton")
