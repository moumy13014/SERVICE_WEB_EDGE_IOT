"""
appointment_service.py - AppointmentService SOAP (port 8083).

Operations : createAppointment, getAppointment, listAppointments, cancelAppointment.
Lancement depuis la racine du projet :  python -m services.appointment_service
"""
from datetime import datetime
from xml.sax.saxutils import escape

import requests
from flask import Flask, Response, request

from common.soap_utils import (SOAP_NS, get_header_value, parse_soap_request,
                               soap_fault, soap_response)
from database.models import Appointment, Doctor, Patient, SessionLocal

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


@app.route('/AppointmentService', methods=['POST'])
def appointment_service():
    try:
        operation, body = parse_soap_request(request.data)
    except Exception:
        return soap_fault("Client", "Enveloppe SOAP invalide", 400)

    try:
        utilisateur = utilisateur_courant()
        if utilisateur is None:
            return soap_fault("Client", "Invalid or missing token", 401)
        user_id, role = utilisateur

        if operation == 'createAppointment':
            return handle_create_appointment(body, user_id, role)
        elif operation == 'getAppointment':
            return handle_get_appointment(body, user_id, role)
        elif operation == 'listAppointments':
            return handle_list_appointments(body, user_id, role)
        elif operation == 'cancelAppointment':
            return handle_cancel_appointment(body, user_id, role)
        return soap_fault("Client", f"Operation inconnue : {escape(operation)}", 400)
    except DemandeInvalide as erreur:
        return soap_fault("Client", escape(str(erreur)), 400)
    except Exception:
        app.logger.exception("Erreur interne")
        return soap_fault("Server", "Erreur interne du service", 500)


def mon_patient_id(db, user_id):
    # Le jeton donne un user_id ; les rendez-vous parlent de patient_id
    patient = db.query(Patient).filter_by(user_id=user_id).first()
    return patient.id if patient else None


def mon_medecin_id(db, user_id):
    doctor = db.query(Doctor).filter_by(user_id=user_id).first()
    return doctor.id if doctor else None


def peut_voir(db, rdv, user_id, role):
    """Le patient du rendez-vous, son medecin et l'admin."""
    if role == 'admin':
        return True
    if role == 'patient':
        return rdv.patient_id == mon_patient_id(db, user_id)
    if role == 'doctor':
        return rdv.doctor_id == mon_medecin_id(db, user_id)
    return False


def trouver_rdv(db, body):
    appointment_id = lire_entier(body, 'appointmentId')
    rdv = db.get(Appointment, appointment_id)
    if rdv is None:
        raise DemandeInvalide(f"Rendez-vous introuvable : {appointment_id}")
    return rdv


def creneau_pris(db, colonne, valeur, debut, fin):
    # Chevauchement : le nouveau commence avant la fin de l'ancien
    # et finit apres son debut ; un rendez-vous annule ne bloque rien
    conflit = db.query(Appointment).filter(
        colonne == valeur,
        Appointment.status != 'cancelled',
        Appointment.start_time < fin,
        Appointment.end_time > debut,
    ).first()
    return conflit is not None


def handle_create_appointment(body, user_id, role):
    # 1. champs presents et bien formes
    patient_id = lire_entier(body, 'patientId')
    doctor_id = lire_entier(body, 'doctorId')
    debut = lire_date(body, 'startTime')
    fin = lire_date(body, 'endTime')
    reason = (body.findtext('reason') or '').strip()      # le motif peut etre vide

    with SessionLocal() as db:
        # 2. le patient et le medecin existent
        if db.get(Patient, patient_id) is None:
            raise DemandeInvalide(f"Patient introuvable : {patient_id}")
        if db.get(Doctor, doctor_id) is None:
            raise DemandeInvalide(f"Medecin introuvable : {doctor_id}")

        # 3. droits
        if role == 'patient' and patient_id != mon_patient_id(db, user_id):
            return soap_fault("Client.AccessDenied",
                              "Un patient ne prend rendez-vous que pour lui-meme")
        if role == 'doctor' and doctor_id != mon_medecin_id(db, user_id):
            return soap_fault("Client.AccessDenied",
                              "Un medecin ne planifie que dans son agenda")

        # 4. dates coherentes
        if fin <= debut:
            raise DemandeInvalide("endTime doit etre apres startTime")
        if debut < datetime.now():
            raise DemandeInvalide("Le creneau est dans le passe")

        # 5. creneau libre pour le medecin et pour le patient
        if creneau_pris(db, Appointment.doctor_id, doctor_id, debut, fin):
            raise DemandeInvalide("Le medecin a deja un rendez-vous sur ce creneau")
        if creneau_pris(db, Appointment.patient_id, patient_id, debut, fin):
            raise DemandeInvalide("Le patient a deja un rendez-vous sur ce creneau")

        rdv = Appointment(patient_id=patient_id, doctor_id=doctor_id,
                          start_time=debut, end_time=fin,
                          reason=reason, status='scheduled')
        db.add(rdv)
        db.commit()
        return soap_response('createAppointment',
                             {'appointmentId': rdv.id, 'status': rdv.status})


def handle_get_appointment(body, user_id, role):
    with SessionLocal() as db:
        rdv = trouver_rdv(db, body)
        if not peut_voir(db, rdv, user_id, role):
            return soap_fault("Client.AccessDenied", "Acces refuse a ce rendez-vous")
        return soap_response('getAppointment', {
            'appointmentId': rdv.id,
            'patientId': rdv.patient_id,
            'patientName': escape(rdv.patient.user.full_name),
            'doctorId': rdv.doctor_id,
            'doctorName': 'Dr. ' + escape(rdv.doctor.user.last_name),
            'startTime': rdv.start_time.isoformat(),
            'endTime': rdv.end_time.isoformat(),
            'status': rdv.status,
            'reason': escape(rdv.reason or ''),
        })


def handle_list_appointments(body, user_id, role):
    # Filtres facultatifs : on ne les lit que s'ils sont remplis
    doctor_id = None
    patient_id = None
    if (body.findtext('doctorId') or '').strip():
        doctor_id = lire_entier(body, 'doctorId')
    if (body.findtext('patientId') or '').strip():
        patient_id = lire_entier(body, 'patientId')

    with SessionLocal() as db:
        # Chacun ne voit que ce qui le concerne
        if role == 'patient':
            mien = mon_patient_id(db, user_id)
            if patient_id is not None and patient_id != mien:
                return soap_fault("Client.AccessDenied",
                                  "Ce patient ne peut consulter que ses propres rendez-vous")
            patient_id = mien
        elif role == 'doctor':
            mien = mon_medecin_id(db, user_id)
            if doctor_id is not None and doctor_id != mien:
                return soap_fault("Client.AccessDenied",
                                  "Un medecin ne consulte que son agenda")
            doctor_id = mien

        requete = db.query(Appointment)
        if doctor_id is not None:
            requete = requete.filter(Appointment.doctor_id == doctor_id)
        if patient_id is not None:
            requete = requete.filter(Appointment.patient_id == patient_id)
        # Une liste vide n'est pas une erreur
        return reponse_liste(requete.order_by(Appointment.start_time).all())


def reponse_liste(rendez_vous):
    # soap_response ne sait pas repeter une balise : on ecrit la liste a la main
    blocs = ''
    for r in rendez_vous:
        blocs += f'''
      <appointment>
        <id>{r.id}</id>
        <patientName>{escape(r.patient.user.full_name)}</patientName>
        <doctorName>Dr. {escape(r.doctor.user.last_name)}</doctorName>
        <startTime>{r.start_time.isoformat()}</startTime>
        <status>{r.status}</status>
        <reason>{escape(r.reason or '')}</reason>
      </appointment>'''
    xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<soap:Envelope xmlns:soap="{SOAP_NS}">
  <soap:Body>
    <listAppointmentsResponse>{blocs}
    </listAppointmentsResponse>
  </soap:Body>
</soap:Envelope>'''
    return Response(xml, mimetype='text/xml')


def handle_cancel_appointment(body, user_id, role):
    with SessionLocal() as db:
        rdv = trouver_rdv(db, body)
        if not peut_voir(db, rdv, user_id, role):
            return soap_fault("Client.AccessDenied", "Acces refuse a ce rendez-vous")
        # On garde la ligne (tracabilite) ; rappeler l'operation ne change rien
        if rdv.status != 'cancelled':
            rdv.status = 'cancelled'
            db.commit()
        return soap_response('cancelAppointment',
                             {'appointmentId': rdv.id, 'status': rdv.status})


if __name__ == '__main__':
    app.run(port=8083)
