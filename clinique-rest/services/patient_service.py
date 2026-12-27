"""
patient_service.py - PatientService REST (port 8084, optionnel).

POST /patients      : creer un compte patient et sa fiche (admin)
GET  /patients/{id} : lire une fiche patient (sans mot de passe)
"""
from datetime import date
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Request, Response
from pydantic import BaseModel, Field

from common.rest_utils import (ApiError, current_user, install_error_handlers,
                               problem)
from database.models import Appointment, Doctor, Patient, SessionLocal, User

# Au-dela de cette limite, SQLite plante (erreur 500) ; ici on obtient un 422
Identifiant = Annotated[int, Field(gt=0, lt=2**63)]


def entetes_internes(x_user_id: Annotated[Identifiant | None, Header()] = None,
                     x_user_role: Annotated[str | None, Header()] = None):
    """Declare les en-tetes X-User-* pour pouvoir les saisir dans /docs."""


# redirect_slashes=False : sinon "/patients/" repond 307 vers l'adresse
# interne du service, que le client ne doit pas connaitre
app = FastAPI(title="PatientService", redirect_slashes=False,
              dependencies=[Depends(entetes_internes)])
install_error_handlers(app)


@app.exception_handler(Exception)
async def erreur_interne(request: Request, exc: Exception):
    # rest_utils ne couvre pas les bugs : sans ceci, un 500 sort en texte brut
    return problem(500, "Erreur interne", "Le service a rencontre un probleme")


class PatientCreate(BaseModel):
    username: str
    password: str
    email: str
    firstName: str
    lastName: str
    dateOfBirth: date
    # colonnes facultatives de la table patients
    gender: str | None = None
    address: str | None = None
    phone: str | None = None
    emergencyContact: str | None = None
    insuranceNumber: str | None = None
    bloodType: str | None = None
    allergies: str | None = None


def medecin_suit(db, doctor_id, patient_id):
    # Un medecin suit un patient s'ils ont un rendez-vous non annule ensemble
    return db.query(Appointment).filter(
        Appointment.doctor_id == doctor_id,
        Appointment.patient_id == patient_id,
        Appointment.status != "cancelled",
    ).first() is not None


def check_access(db, user, patient):
    """Le patient lui-meme, ses medecins, l'admin."""
    if user["role"] == "admin":
        return
    if user["role"] == "patient" and patient.user_id == user["id"]:
        return
    if user["role"] == "doctor":
        # Le Gateway donne un user_id : on passe par la table doctors
        doctor = db.query(Doctor).filter_by(user_id=user["id"]).first()
        if doctor and medecin_suit(db, doctor.id, patient.id):
            return
    raise ApiError(403, "Acces refuse", "Cette fiche patient ne vous est pas accessible")


def to_json(patient):
    # Jamais le mot de passe, meme hache
    u = patient.user
    return {"id": patient.id, "userId": u.id, "username": u.username,
            "email": u.email, "firstName": u.first_name, "lastName": u.last_name,
            "dateOfBirth": patient.date_of_birth.isoformat(),
            "gender": patient.gender, "address": patient.address,
            "phone": patient.phone, "emergencyContact": patient.emergency_contact,
            "insuranceNumber": patient.insurance_number,
            "bloodType": patient.blood_type, "allergies": patient.allergies}


@app.post("/patients", status_code=201,
          responses={403: {"description": "Seul l'admin cree un patient"},
                     409: {"description": "username ou email deja pris"},
                     422: {"description": "Donnees invalides"}})
def create_patient(data: PatientCreate, request: Request, response: Response):
    """Cree le compte et la fiche d'un patient (admin seulement)."""
    user = current_user(request)
    if user["role"] != "admin":
        raise ApiError(403, "Acces refuse", "Seul l'administrateur cree un patient")
    # bcrypt ne prend que 72 octets : au-dela, le mot de passe serait tronque
    if len(data.password.encode("utf-8")) > 72:
        raise ApiError(422, "Mot de passe trop long", "72 octets au plus")

    with SessionLocal() as db:
        if db.query(User).filter_by(username=data.username).first():
            raise ApiError(409, "Compte existant", "Ce username est deja pris")
        if db.query(User).filter_by(email=data.email).first():
            raise ApiError(409, "Compte existant", "Cet email est deja pris")

        compte = User(username=data.username, email=data.email, role="patient",
                      first_name=data.firstName, last_name=data.lastName)
        compte.set_password(data.password)           # hash bcrypt
        db.add(compte)
        db.flush()                                   # donne compte.id
        patient = Patient(user_id=compte.id, date_of_birth=data.dateOfBirth,
                          gender=data.gender, address=data.address,
                          phone=data.phone, emergency_contact=data.emergencyContact,
                          insurance_number=data.insuranceNumber,
                          blood_type=data.bloodType, allergies=data.allergies)
        db.add(patient)
        db.commit()
        response.headers["Location"] = f"/api/patients/{patient.id}"
        return to_json(patient)


@app.get("/patients/{patient_id}",
         responses={403: {"description": "Fiche non accessible"},
                    404: {"description": "Patient introuvable"},
                    422: {"description": "Identifiant invalide"}})
def get_patient(patient_id: Identifiant, request: Request):
    """Renvoie la fiche d'un patient."""
    user = current_user(request)
    with SessionLocal() as db:
        patient = db.get(Patient, patient_id)
        if patient is None:
            raise ApiError(404, "Patient introuvable", f"Aucun patient {patient_id}")
        check_access(db, user, patient)
        return to_json(patient)
