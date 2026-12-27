"""
medical_record_service.py - MedicalRecordService REST (port 8085, optionnel).

POST /records              : ajouter une entree au dossier d'un patient
GET  /records?patientId=.. : lire le dossier d'un patient
"""
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Request, Response
from pydantic import BaseModel, Field

from common.rest_utils import (ApiError, current_user, install_error_handlers,
                               problem)
from database.models import (Appointment, Doctor, MedicalRecord, Patient,
                             SessionLocal)

# Au-dela de cette limite, SQLite plante (erreur 500) ; ici on obtient un 422
Identifiant = Annotated[int, Field(gt=0, lt=2**63)]


def entetes_internes(x_user_id: Annotated[Identifiant | None, Header()] = None,
                     x_user_role: Annotated[str | None, Header()] = None):
    """Declare les en-tetes X-User-* pour pouvoir les saisir dans /docs."""


# redirect_slashes=False : sinon "/records/" repond 307 vers l'adresse
# interne du service, que le client ne doit pas connaitre
app = FastAPI(title="MedicalRecordService", redirect_slashes=False,
              dependencies=[Depends(entetes_internes)])
install_error_handlers(app)


@app.exception_handler(Exception)
async def erreur_interne(request: Request, exc: Exception):
    # rest_utils ne couvre pas les bugs : sans ceci, un 500 sort en texte brut
    return problem(500, "Erreur interne", "Le service a rencontre un probleme")


class RecordCreate(BaseModel):
    patientId: Identifiant
    diagnosis: str
    notes: str | None = None
    doctorId: Identifiant | None = None      # obligatoire seulement pour l'admin


def medecin_suit(db, doctor_id, patient_id):
    # Un medecin suit un patient s'ils ont un rendez-vous non annule ensemble
    return db.query(Appointment).filter(
        Appointment.doctor_id == doctor_id,
        Appointment.patient_id == patient_id,
        Appointment.status != "cancelled",
    ).first() is not None


def mon_medecin(db, user_id):
    # Le Gateway donne un user_id : on passe par la table doctors
    return db.query(Doctor).filter_by(user_id=user_id).first()


def check_lecture(db, user, patient):
    """Le patient lui-meme, ses medecins, l'admin."""
    if user["role"] == "admin":
        return
    if user["role"] == "patient" and patient.user_id == user["id"]:
        return
    if user["role"] == "doctor":
        doctor = mon_medecin(db, user["id"])
        if doctor and medecin_suit(db, doctor.id, patient.id):
            return
    raise ApiError(403, "Acces refuse", "Ce dossier ne vous est pas accessible")


def to_json(record):
    return {"id": record.id, "patientId": record.patient_id,
            "doctorId": record.doctor_id, "diagnosis": record.diagnosis,
            "notes": record.notes, "createdAt": record.created_at.isoformat()}


@app.post("/records", status_code=201,
          responses={403: {"description": "Patient non suivi ou role refuse"},
                     422: {"description": "Donnees invalides"}})
def create_record(data: RecordCreate, request: Request, response: Response):
    """Ajoute une entree au dossier : medecin du patient, ou admin avec doctorId."""
    user = current_user(request)
    if user["role"] not in ("doctor", "admin"):
        raise ApiError(403, "Acces refuse",
                       "Seuls les medecins et l'admin ecrivent au dossier")

    with SessionLocal() as db:
        # Comme pour les rendez-vous : l'URI est bonne, le contenu est faux
        patient = db.get(Patient, data.patientId)
        if patient is None:
            raise ApiError(422, "Patient introuvable", f"Aucun patient {data.patientId}")

        if user["role"] == "doctor":
            doctor = mon_medecin(db, user["id"])
            if doctor is None or not medecin_suit(db, doctor.id, patient.id):
                raise ApiError(403, "Acces refuse", "Ce patient n'est pas suivi par vous")
            doctor_id = doctor.id
        else:
            # La table exige un medecin : l'admin doit le designer
            if data.doctorId is None or db.get(Doctor, data.doctorId) is None:
                raise ApiError(422, "Medecin introuvable",
                               "L'admin doit donner un doctorId existant")
            doctor_id = data.doctorId

        record = MedicalRecord(patient_id=patient.id, doctor_id=doctor_id,
                               diagnosis=data.diagnosis, notes=data.notes)
        db.add(record)
        db.commit()
        # Pas de GET /records/{id} dans le sujet : Location pointe vers le dossier
        response.headers["Location"] = f"/api/records?patientId={patient.id}"
        return to_json(record)


@app.get("/records",
         responses={403: {"description": "Dossier non accessible"},
                    404: {"description": "Patient introuvable"},
                    422: {"description": "patientId absent ou invalide"}})
def list_records(patientId: Identifiant, request: Request):
    """Renvoie le dossier medical d'un patient (vide : 200)."""
    user = current_user(request)
    with SessionLocal() as db:
        patient = db.get(Patient, patientId)
        if patient is None:
            raise ApiError(404, "Patient introuvable", f"Aucun patient {patientId}")
        check_lecture(db, user, patient)
        entrees = (db.query(MedicalRecord).filter_by(patient_id=patient.id)
                   .order_by(MedicalRecord.created_at, MedicalRecord.id).all())
        return {"total": len(entrees), "items": [to_json(e) for e in entrees]}
