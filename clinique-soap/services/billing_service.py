"""
billing_service.py - BillingService SOAP (port 8082).

Operations : createInvoice, getInvoice.
Lancement depuis la racine du projet :  python -m services.billing_service
"""
import math
from xml.sax.saxutils import escape

import requests
from flask import Flask, request

from common.soap_utils import (SOAP_NS, get_header_value, parse_soap_request,
                               soap_fault, soap_response)
from database.models import Appointment, Invoice, Patient, SessionLocal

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


@app.route('/BillingService', methods=['POST'])
def billing_service():
    try:
        operation, body = parse_soap_request(request.data)
    except Exception:
        return soap_fault("Client", "Enveloppe SOAP invalide", 400)

    try:
        utilisateur = utilisateur_courant()
        if utilisateur is None:
            return soap_fault("Client", "Invalid or missing token", 401)
        user_id, role = utilisateur

        if operation == 'createInvoice':
            return handle_create_invoice(body, user_id, role)
        elif operation == 'getInvoice':
            return handle_get_invoice(body, user_id, role)
        return soap_fault("Client", f"Operation inconnue : {escape(operation)}", 400)
    except DemandeInvalide as erreur:
        return soap_fault("Client", escape(str(erreur)), 400)
    except Exception:
        app.logger.exception("Erreur interne")
        return soap_fault("Server", "Erreur interne du service", 500)


def lire_montant(body):
    texte = lire_texte(body, 'amount')
    try:
        montant = float(texte)
    except ValueError:
        raise DemandeInvalide("amount doit etre un nombre")
    # float() accepte "nan" et "inf" : on les refuse explicitement
    if not math.isfinite(montant) or montant <= 0:
        raise DemandeInvalide("amount doit etre strictement positif")
    return round(montant, 2)


def handle_create_invoice(body, user_id, role):
    # 1. la facturation est confiee a l'administrateur
    if role != 'admin':
        return soap_fault("Client.AccessDenied",
                          "Seul l'administrateur peut facturer")

    # 2-3. parametres bien formes
    appointment_id = lire_entier(body, 'appointmentId')
    montant = lire_montant(body)

    with SessionLocal() as db:
        # 4. le rendez-vous existe et n'est pas annule
        rdv = db.get(Appointment, appointment_id)
        if rdv is None:
            raise DemandeInvalide(f"Rendez-vous introuvable : {appointment_id}")
        if rdv.status == 'cancelled':
            raise DemandeInvalide("Un rendez-vous annule ne se facture pas")

        # 5. un rendez-vous, une facture
        if db.query(Invoice).filter_by(appointment_id=rdv.id).first() is not None:
            raise DemandeInvalide("Ce rendez-vous a deja une facture")

        facture = Invoice(appointment_id=rdv.id, amount=montant, status='pending')
        db.add(facture)
        db.commit()
        return soap_response('createInvoice',
                             {'invoiceId': facture.id, 'status': facture.status})


def handle_get_invoice(body, user_id, role):
    invoice_id = lire_entier(body, 'invoiceId')
    with SessionLocal() as db:
        facture = db.get(Invoice, invoice_id)
        if facture is None:
            raise DemandeInvalide(f"Facture introuvable : {invoice_id}")

        # L'admin voit tout, le patient ses factures, le medecin rien
        if role == 'patient':
            patient = db.query(Patient).filter_by(user_id=user_id).first()
            if patient is None or facture.appointment.patient_id != patient.id:
                return soap_fault("Client.AccessDenied", "Acces refuse a cette facture")
        elif role != 'admin':
            return soap_fault("Client.AccessDenied", "Acces refuse a cette facture")

        return soap_response('getInvoice', {
            'invoiceId': facture.id,
            'appointmentId': facture.appointment_id,
            'amount': f"{facture.amount:.2f}",
            'status': facture.status,
            'createdAt': facture.created_at.replace(microsecond=0).isoformat(),
            'paidAt': facture.paid_at.isoformat() if facture.paid_at else '',
        })


if __name__ == '__main__':
    app.run(port=8082)
