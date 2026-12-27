"""
appointment_service.py - AppointmentService REST (port 8083).

POST   /appointments       : creer un rendez-vous (201 + Location, HAL)
GET    /appointments/{id}  : lire un rendez-vous (HAL)
GET    /appointments       : lister, filtrer (doctorId, patientId), paginer
DELETE /appointments/{id}  : annuler (204)
"""
from datetime import datetime
from threading import Lock
from typing import Annotated
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from pydantic import BaseModel, Field, NaiveDatetime

from common.rest_utils import (ApiError, current_user, hal,
                               install_error_handlers, problem)
from database.models import Appointment, Doctor, Patient, SessionLocal

# Au-dela de cette limite, SQLite plante (erreur 500) ; ici on obtient un 422
Identifiant = Annotated[int, Field(gt=0, lt=2**63)]


def entetes_internes(x_user_id: Annotated[Identifiant | None, Header()] = None,
                     x_user_role: Annotated[str | None, Header()] = None):
    """Declare les en-tetes X-User-* pour pouvoir les saisir dans /docs."""


# redirect_slashes=False : sinon "/appointments/" repond 307 vers l'adresse
# interne du service, que le client ne doit pas connaitre
app = FastAPI(title="AppointmentService", redirect_slashes=False,
              dependencies=[Depends(entetes_internes)])
install_error_handlers(app)


@app.exception_handler(Exception)
async def erreur_interne(request: Request, exc: Exception):
    # rest_utils ne couvre pas les bugs : sans ceci, un 500 sort en texte brut
    return problem(500, "Erreur interne", "Le service a rencontre un probleme")


# Verifier qu'un creneau est libre puis l'enregistrer doit etre une seule
# etape : sans verrou, deux demandes simultanees prendraient le meme creneau
verrou = Lock()


class AppointmentCreate(BaseModel):
    patientId: Identifiant
    doctorId: Identifiant
    # NaiveDatetime : une date avec fuseau ("...Z") donne 422, au lieu de
    # planter quand on la compare a datetime.now()
    startTime: NaiveDatetime
    endTime: NaiveDatetime
    reason: str | None = None


# ------------------------------------------------------------------ aides
def mon_patient_id(db, user_id):
    # Le Gateway donne un user_id ; les rendez-vous parlent de patient_id
    patient = db.query(Patient).filter_by(user_id=user_id).first()
    return patient.id if patient else None


def mon_medecin_id(db, user_id):
    doctor = db.query(Doctor).filter_by(user_id=user_id).first()
    return doctor.id if doctor else None


def find_appointment(db, appointment_id):
    # Recoit la session de la route : avec sa propre session, lire ensuite
    # appointment.patient.user_id leverait DetachedInstanceError
    return db.get(Appointment, appointment_id)


def check_access(user, appointment):
    """user = current_user(request) : {'id': ..., 'role': ...}"""
    if user["role"] == "admin":
        return                                   # acces complet
    if user["role"] == "patient":
        if appointment.patient.user_id != user["id"]:
            raise ApiError(403, "Acces refuse",
                           "Ce rendez-vous ne vous appartient pas")
    elif user["role"] == "doctor":
        if appointment.doctor.user_id != user["id"]:
            raise ApiError(403, "Acces refuse",
                           "Ce rendez-vous n'est pas dans votre agenda")
    else:
        # Correction n° 7 : l'enonce laissait passer un role inconnu
        raise ApiError(403, "Acces refuse", "Role non autorise")


def check_creation(db, user, data):
    """Un patient pour lui-meme, un medecin dans son agenda, l'admin pour tous."""
    if user["role"] == "admin":
        return
    if user["role"] == "patient" and mon_patient_id(db, user["id"]) == data.patientId:
        return
    if user["role"] == "doctor" and mon_medecin_id(db, user["id"]) == data.doctorId:
        return
    raise ApiError(403, "Acces refuse",
                   "Vous ne pouvez pas prendre ce rendez-vous")


def creneau_pris(db, colonne, valeur, debut, fin):
    # Chevauchement : le nouveau commence avant la fin de l'ancien et finit
    # apres son debut ; un rendez-vous annule ne bloque rien
    conflit = db.query(Appointment).filter(
        colonne == valeur,
        Appointment.status != "cancelled",
        Appointment.start_time < fin,
        Appointment.end_time > debut,
    ).first()
    return conflit is not None


def to_hal(a):
    links = {"self": f"/api/appointments/{a.id}"}
    if a.status == "scheduled":      # lien conditionnel !
        links["cancel"] = (f"/api/appointments/{a.id}", "DELETE")
    # Correction n° 6 : startTime et endTime manquaient (exemple 4.6.1)
    return hal({"id": a.id, "patientId": a.patient_id,
                "doctorId": a.doctor_id,
                "startTime": a.start_time.isoformat(),
                "endTime": a.end_time.isoformat(),
                "status": a.status}, **links)


def liste_hal(rdvs, total, page, size, filtres):
    def adresse(numero):
        return "/api/appointments?" + urlencode(
            {**filtres, "page": numero, "size": size})

    liens = {"self": adresse(page)}
    if page * size < total:              # plus de page suivante, plus de lien
        liens["next"] = adresse(page + 1)
    return hal({"total": total, "page": page, "size": size,
                "items": [to_hal(a) for a in rdvs]}, **liens)


# ------------------------------------------------------------------ routes
@app.post("/appointments", status_code=201,
          responses={403: {"description": "Rendez-vous pour un autre"},
                     409: {"description": "Creneau deja pris"},
                     422: {"description": "Donnees invalides"}})
def create_appointment(data: AppointmentCreate, request: Request,
                       response: Response):
    """Cree un rendez-vous si le creneau est libre (201 + Location)."""
    user = current_user(request)
    with verrou, SessionLocal() as db:
        # 1. droits
        check_creation(db, user, data)

        # 2. le patient et le medecin existent : l'URI est bonne, c'est le
        #    contenu qui est faux, d'ou 422 et non 404
        if db.get(Patient, data.patientId) is None:
            raise ApiError(422, "Patient introuvable",
                           f"Aucun patient {data.patientId}")
        if db.get(Doctor, data.doctorId) is None:
            raise ApiError(422, "Medecin introuvable",
                           f"Aucun medecin {data.doctorId}")

        # 3. et 4. des horaires coherents
        if data.endTime <= data.startTime:
            raise ApiError(422, "Horaires invalides",
                           "endTime doit etre apres startTime")
        if data.startTime < datetime.now():
            raise ApiError(422, "Creneau dans le passe",
                           "Choisissez une date future")

        # 5. le creneau est libre pour le medecin et pour le patient
        if creneau_pris(db, Appointment.doctor_id, data.doctorId,
                        data.startTime, data.endTime):
            raise ApiError(409, "Creneau indisponible",
                           "Le medecin a deja un rendez-vous sur ce creneau")
        if creneau_pris(db, Appointment.patient_id, data.patientId,
                        data.startTime, data.endTime):
            raise ApiError(409, "Creneau indisponible",
                           "Le patient a deja un rendez-vous sur ce creneau")

        appointment = Appointment(patient_id=data.patientId,
                                  doctor_id=data.doctorId,
                                  start_time=data.startTime,
                                  end_time=data.endTime,
                                  reason=data.reason, status="scheduled")
        db.add(appointment)
        db.commit()
        response.headers["Location"] = f"/api/appointments/{appointment.id}"
        return to_hal(appointment)


@app.get("/appointments/{appointment_id}",
         responses={403: {"description": "Rendez-vous d'un autre"},
                    404: {"description": "Rendez-vous introuvable"},
                    422: {"description": "Identifiant invalide"}})
def get_appointment(appointment_id: Identifiant, request: Request):
    """Renvoie un rendez-vous au format HAL (lien cancel si annulable)."""
    user = current_user(request)
    with SessionLocal() as db:
        appointment = find_appointment(db, appointment_id)
        if appointment is None:
            raise ApiError(404, "Rendez-vous introuvable",
                           f"Aucun rendez-vous {appointment_id}")
        check_access(user, appointment)
        return to_hal(appointment)


@app.get("/appointments",
         responses={422: {"description": "Filtre ou pagination invalide"}})
def list_appointments(request: Request,
                      doctorId: Identifiant | None = None,
                      patientId: Identifiant | None = None,
                      page: int = Query(1, ge=1, le=1_000_000),
                      size: int = Query(20, ge=1, le=100)):
    """Liste les rendez-vous visibles par l'appelant, filtres et pagines."""
    user = current_user(request)
    with SessionLocal() as db:
        requete = db.query(Appointment)
        # D'abord le role : un filtre ne peut que restreindre ce qu'on voit
        if user["role"] == "patient":
            requete = requete.filter(
                Appointment.patient_id == mon_patient_id(db, user["id"]))
        elif user["role"] == "doctor":
            requete = requete.filter(
                Appointment.doctor_id == mon_medecin_id(db, user["id"]))
        elif user["role"] != "admin":
            raise ApiError(403, "Acces refuse", "Role non autorise")

        # Puis les filtres ; on les garde pour que le lien next les conserve
        filtres = {}
        if doctorId is not None:
            requete = requete.filter(Appointment.doctor_id == doctorId)
            filtres["doctorId"] = doctorId
        if patientId is not None:
            requete = requete.filter(Appointment.patient_id == patientId)
            filtres["patientId"] = patientId

        total = requete.count()
        rdvs = (requete.order_by(Appointment.start_time, Appointment.id)
                .offset((page - 1) * size).limit(size).all())
        return liste_hal(rdvs, total, page, size, filtres)


@app.delete("/appointments/{appointment_id}", status_code=204,
            responses={403: {"description": "Rendez-vous d'un autre"},
                       404: {"description": "Rendez-vous introuvable"},
                       409: {"description": "Rendez-vous termine"},
                       422: {"description": "Identifiant invalide"}})
def cancel_appointment(appointment_id: Identifiant, request: Request):
    """Annule un rendez-vous (la ligne reste, son statut passe a cancelled)."""
    user = current_user(request)
    with SessionLocal() as db:
        appointment = find_appointment(db, appointment_id)
        if appointment is None:
            raise ApiError(404, "Rendez-vous introuvable",
                           f"Aucun rendez-vous {appointment_id}")
        check_access(user, appointment)
        # Pas de lien cancel sur un rendez-vous termine : le service refuse aussi
        if appointment.status == "completed":
            raise ApiError(409, "Rendez-vous termine",
                           "Un rendez-vous termine ne peut pas etre annule")
        # Idempotent : annuler deux fois laisse le meme etat
        appointment.status = "cancelled"
        db.commit()
    return Response(status_code=204)
