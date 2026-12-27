"""
medical_record_service.py - MedicalRecordService SOAP (port 8085, optionnel dans l'enonce).

Operations : addMedicalEntry, getMedicalRecord.
Lancement depuis la racine du projet :  python -m services.medical_record_service
"""
from xml.sax.saxutils import escape

import requests
from flask import Flask, Response, request

from common.soap_utils import (SOAP_NS, get_header_value, parse_soap_request,
                               soap_fault, soap_response)
from database.models import (Appointment, Doctor, MedicalRecord, Patient,
                             SessionLocal)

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


@app.route('/MedicalRecordService', methods=['POST'])
def medical_record_service():
    try:
        operation, body = parse_soap_request(request.data)
    except Exception:
        return soap_fault("Client", "Enveloppe SOAP invalide", 400)

    try:
        utilisateur = utilisateur_courant()
        if utilisateur is None:
            return soap_fault("Client", "Invalid or missing token", 401)
        user_id, role = utilisateur

        if operation == 'addMedicalEntry':
            return handle_add_medical_entry(body, user_id, role)
        elif operation == 'getMedicalRecord':
            return handle_get_medical_record(body, user_id, role)
        return soap_fault("Client", f"Operation inconnue : {escape(operation)}", 400)
    except DemandeInvalide as erreur:
        return soap_fault("Client", escape(str(erreur)), 400)
    except Exception:
        app.logger.exception("Erreur interne")
        return soap_fault("Server", "Erreur interne du service", 500)


def medecin_suit(db, doctor_id, patient_id):
    # "Suivre" un patient = au moins un rendez-vous non annule avec lui
    rdv = db.query(Appointment).filter(
        Appointment.doctor_id == doctor_id,
        Appointment.patient_id == patient_id,
        Appointment.status != 'cancelled',
    ).first()
    return rdv is not None


def trouver_patient(db, body):
    patient_id = lire_entier(body, 'patientId')
    patient = db.get(Patient, patient_id)
    if patient is None:
        raise DemandeInvalide(f"Patient introuvable : {patient_id}")
    return patient


def handle_add_medical_entry(body, user_id, role):
    with SessionLocal() as db:
        patient = trouver_patient(db, body)

        if role == 'doctor':
            # L'auteur est le medecin connecte, et seulement pour ses patients
            medecin = db.query(Doctor).filter_by(user_id=user_id).first()
            if medecin is None or not medecin_suit(db, medecin.id, patient.id):
                return soap_fault("Client.AccessDenied",
                                  "Ce patient n'est pas suivi par vous")
            doctor_id = medecin.id
        elif role == 'admin':
            # La table exige un medecin : l'admin doit le designer
            doctor_id = lire_entier(body, 'doctorId')
            if db.get(Doctor, doctor_id) is None:
                raise DemandeInvalide(f"Medecin introuvable : {doctor_id}")
        else:
            return soap_fault("Client.AccessDenied",
                              "Seuls les medecins et l'admin ecrivent au dossier")

        diagnosis = lire_texte(body, 'diagnosis')
        notes = (body.findtext('notes') or '').strip()

        entree = MedicalRecord(patient_id=patient.id, doctor_id=doctor_id,
                               diagnosis=diagnosis, notes=notes)
        db.add(entree)
        db.commit()
        return soap_response('addMedicalEntry', {'recordId': entree.id})


def handle_get_medical_record(body, user_id, role):
    with SessionLocal() as db:
        patient = trouver_patient(db, body)

        # Le patient lui-meme, ses medecins, l'admin
        autorise = role == 'admin'
        if role == 'patient':
            autorise = patient.user_id == user_id
        elif role == 'doctor':
            medecin = db.query(Doctor).filter_by(user_id=user_id).first()
            autorise = medecin is not None and medecin_suit(db, medecin.id, patient.id)
        if not autorise:
            return soap_fault("Client.AccessDenied", "Acces refuse a ce dossier")

        entrees = (db.query(MedicalRecord).filter_by(patient_id=patient.id)
                   .order_by(MedicalRecord.created_at).all())
        # Un dossier vide n'est pas une erreur
        return reponse_dossier(entrees)


def reponse_dossier(entrees):
    # soap_response ne sait pas repeter une balise : on ecrit la liste a la main
    blocs = ''
    for e in entrees:
        blocs += f'''
      <entry>
        <id>{e.id}</id>
        <doctorName>Dr. {escape(e.doctor.user.last_name)}</doctorName>
        <diagnosis>{escape(e.diagnosis)}</diagnosis>
        <notes>{escape(e.notes or '')}</notes>
        <createdAt>{e.created_at.replace(microsecond=0).isoformat()}</createdAt>
      </entry>'''
    xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<soap:Envelope xmlns:soap="{SOAP_NS}">
  <soap:Body>
    <getMedicalRecordResponse>{blocs}
    </getMedicalRecordResponse>
  </soap:Body>
</soap:Envelope>'''
    return Response(xml, mimetype='text/xml')


if __name__ == '__main__':
    app.run(port=8085)
