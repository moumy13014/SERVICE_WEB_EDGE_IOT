"""
patient_service.py - PatientService SOAP (port 8084, optionnel dans l'enonce).

Operations : registerPatient, getPatient.
Lancement depuis la racine du projet :  python -m services.patient_service
"""
from datetime import datetime
from xml.sax.saxutils import escape

import requests
from flask import Flask, request

from common.soap_utils import (SOAP_NS, get_header_value, parse_soap_request,
                               soap_fault, soap_response)
from database.models import Appointment, Doctor, Patient, SessionLocal, User

app = Flask(__name__)

AUTH_URL = 'http://127.0.0.1:8081/AuthService'


class DemandeInvalide(Exception):
    """La demande du client est en cause : devient un <Fault> Client."""


def lire_texte(body, nom):
    elem = body.find(nom)
    if elem is None or elem.text is None or not elem.text.strip():
        raise DemandeInvalide(f"Parametre obligatoire manquant : {nom}")
    return elem.text.strip()


def lire_entier(body, nom):
    texte = lire_texte(body, nom)
    try:
        valeur = int(texte)
    except ValueError:
        raise DemandeInvalide(f"{nom} doit etre un entier")
    if not 0 < valeur < 2**63:          # limite d'un entier SQLite
        raise DemandeInvalide(f"{nom} est hors limites")
    return valeur


def lire_date(body, nom):
    texte = lire_texte(body, nom)
    try:
        valeur = datetime.fromisoformat(texte)
    except ValueError:
        raise DemandeInvalide(f"{nom} doit etre une date, ex. 2027-03-01T14:00:00")
    if valeur.tzinfo is not None:
        raise DemandeInvalide(f"{nom} doit etre en heure locale, sans fuseau")
    return valeur


def utilisateur_courant():
    """Demande a AuthService a qui appartient le jeton. Renvoie (user_id, role) ou None."""
    token = get_header_value(request.data, 'AuthToken')
    if not token:
        return None
    enveloppe = f'''<?xml version="1.0" encoding="UTF-8"?>
<soap:Envelope xmlns:soap="{SOAP_NS}">
  <soap:Body>
    <validateToken><token>{escape(token)}</token></validateToken>
  </soap:Body>
</soap:Envelope>'''
    reponse = requests.post(AUTH_URL, data=enveloppe.encode('utf-8'),
                            headers={'Content-Type': 'text/xml'}, timeout=5)
    nom, body = parse_soap_request(reponse.content)
    if nom != 'validateTokenResponse' or body.findtext('valid') != 'true':
        return None
    return int(body.findtext('userId')), body.findtext('role')


@app.route('/PatientService', methods=['POST'])
def patient_service():
    try:
        operation, body = parse_soap_request(request.data)
    except Exception:
        return soap_fault("Client", "Enveloppe SOAP invalide", 400)

    try:
        utilisateur = utilisateur_courant()
        if utilisateur is None:
            return soap_fault("Client", "Invalid or missing token", 401)
        user_id, role = utilisateur

        if operation == 'registerPatient':
            return handle_register_patient(body, user_id, role)
        elif operation == 'getPatient':
            return handle_get_patient(body, user_id, role)
        return soap_fault("Client", f"Operation inconnue : {escape(operation)}", 400)
    except DemandeInvalide as erreur:
        return soap_fault("Client", escape(str(erreur)), 400)
    except Exception:
        app.logger.exception("Erreur interne")
        return soap_fault("Server", "Erreur interne du service", 500)


def texte_facultatif(body, nom):
    return (body.findtext(nom) or '').strip() or None


def medecin_suit(db, doctor_id, patient_id):
    # "Suivre" un patient = au moins un rendez-vous non annule avec lui
    rdv = db.query(Appointment).filter(
        Appointment.doctor_id == doctor_id,
        Appointment.patient_id == patient_id,
        Appointment.status != 'cancelled',
    ).first()
    return rdv is not None


def handle_register_patient(body, user_id, role):
    # L'administrateur gere les utilisateurs (enonce, section 2.3)
    if role != 'admin':
        return soap_fault("Client.AccessDenied",
                          "Seul l'administrateur inscrit des patients")

    username = lire_texte(body, 'username')
    password = lire_texte(body, 'password')
    email = lire_texte(body, 'email')
    first_name = lire_texte(body, 'firstName')
    last_name = lire_texte(body, 'lastName')
    date_of_birth = lire_date(body, 'dateOfBirth').date()

    # bcrypt ne lit que 72 octets : un mot de passe plus long serait tronque
    if len(password.encode('utf-8')) > 72:
        raise DemandeInvalide("password depasse 72 octets")

    with SessionLocal() as db:
        if db.query(User).filter_by(username=username).first():
            raise DemandeInvalide("Nom d'utilisateur deja pris")
        if db.query(User).filter_by(email=email).first():
            raise DemandeInvalide("Email deja pris")

        compte = User(username=username, email=email, role='patient',
                      first_name=first_name, last_name=last_name)
        compte.set_password(password)                # hash bcrypt
        patient = Patient(user=compte, date_of_birth=date_of_birth,
                          gender=texte_facultatif(body, 'gender'),
                          address=texte_facultatif(body, 'address'),
                          phone=texte_facultatif(body, 'phone'),
                          emergency_contact=texte_facultatif(body, 'emergencyContact'),
                          insurance_number=texte_facultatif(body, 'insuranceNumber'),
                          blood_type=texte_facultatif(body, 'bloodType'),
                          allergies=texte_facultatif(body, 'allergies'))
        db.add(patient)
        db.commit()
        return soap_response('registerPatient',
                             {'patientId': patient.id, 'userId': compte.id})


def handle_get_patient(body, user_id, role):
    patient_id = lire_entier(body, 'patientId')
    with SessionLocal() as db:
        patient = db.get(Patient, patient_id)
        if patient is None:
            raise DemandeInvalide(f"Patient introuvable : {patient_id}")

        # Le patient lui-meme, ses medecins, l'admin
        autorise = role == 'admin'
        if role == 'patient':
            autorise = patient.user_id == user_id
        elif role == 'doctor':
            medecin = db.query(Doctor).filter_by(user_id=user_id).first()
            autorise = medecin is not None and medecin_suit(db, medecin.id, patient.id)
        if not autorise:
            return soap_fault("Client.AccessDenied", "Acces refuse a ce patient")

        u = patient.user
        return soap_response('getPatient', {
            'patientId': patient.id,
            'userId': u.id,
            'firstName': escape(u.first_name),
            'lastName': escape(u.last_name),
            'email': escape(u.email),
            'dateOfBirth': patient.date_of_birth.isoformat(),
            'gender': escape(patient.gender or ''),
            'address': escape(patient.address or ''),
            'phone': escape(patient.phone or ''),
            'emergencyContact': escape(patient.emergency_contact or ''),
            'insuranceNumber': escape(patient.insurance_number or ''),
            'bloodType': escape(patient.blood_type or ''),
            'allergies': escape(patient.allergies or ''),
        })


if __name__ == '__main__':
    app.run(port=8084)
