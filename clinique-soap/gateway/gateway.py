"""
gateway.py - Gateway / orchestrateur SOAP-a-SOAP (port 8080).

Point d'entree unique : POST /Gateway.
  1. lit l'operation, puis le jeton dans le <Header><AuthToken> ;
  2. valide ce jeton aupres d'AuthService (validateToken) ;
  3. choisit le service d'apres le nom de l'operation ;
  4. relaie l'enveloppe telle quelle et rend la reponse telle quelle.

Lancement depuis la racine du projet :  python -m gateway.gateway
"""
from xml.sax.saxutils import escape

import requests
from flask import Flask, Response, request

from common.soap_utils import (SOAP_NS, get_header_value, parse_soap_request,
                               soap_fault)

app = Flask(__name__)

# 127.0.0.1 plutot que localhost : evite le detour IPv6 (::1) sous Windows
SERVICES = {
    'auth': 'http://127.0.0.1:8081',
    'billing': 'http://127.0.0.1:8082',
    'appointments': 'http://127.0.0.1:8083',
    'patients': 'http://127.0.0.1:8084',
    'medical_records': 'http://127.0.0.1:8085',
}

# Joue le role d'un <portType> : operation -> (service, endpoint)
OPERATION_ROUTES = {
    'login': ('auth', 'AuthService'),
    'validateToken': ('auth', 'AuthService'),
    'createInvoice': ('billing', 'BillingService'),
    'getInvoice': ('billing', 'BillingService'),
    'createAppointment': ('appointments', 'AppointmentService'),
    'getAppointment': ('appointments', 'AppointmentService'),
    'listAppointments': ('appointments', 'AppointmentService'),
    'cancelAppointment': ('appointments', 'AppointmentService'),
    'registerPatient': ('patients', 'PatientService'),
    'getPatient': ('patients', 'PatientService'),
    'addMedicalEntry': ('medical_records', 'MedicalRecordService'),
    'getMedicalRecord': ('medical_records', 'MedicalRecordService'),
}

TIMEOUT = 10  # secondes : un service bloque ne doit pas bloquer le Gateway


@app.route('/Gateway', methods=['POST'])
def gateway():
    try:
        operation, _ = parse_soap_request(request.data)
    except Exception:
        return soap_fault("Client", "Enveloppe SOAP invalide", 400)

    try:
        # 1. Seule login passe sans jeton
        if operation != 'login':
            token = get_header_value(request.data, 'AuthToken')
            if not token or not validate_token_soap(token):
                return soap_fault("Client", "Invalid or missing token", 401)

        # 2. Router vers le bon service SOAP
        if operation not in OPERATION_ROUTES:
            return soap_fault("Client", f"Operation inconnue : {escape(operation)}", 400)
        service_key, endpoint = OPERATION_ROUTES[operation]
        target_url = f"{SERVICES[service_key]}/{endpoint}"

        # 3. Relayer l'enveloppe telle quelle ; on garde le code HTTP du
        #    service, sinon une erreur ressortirait en 200
        response = requests.post(target_url, data=request.data,
                                 headers={'Content-Type': 'text/xml'},
                                 timeout=TIMEOUT)
        return Response(response.content, status=response.status_code,
                        mimetype='text/xml')
    except Exception:
        # Service injoignable ou reponse illisible : la faute n'est pas au client
        app.logger.exception("Erreur interne")
        return soap_fault("Server", "Service indisponible", 500)


def validate_token_soap(token):
    """Valide un jeton en appelant AuthService (SOAP-a-SOAP)."""
    soap_request = f'''<?xml version="1.0" encoding="UTF-8"?>
<soap:Envelope xmlns:soap="{SOAP_NS}">
  <soap:Body>
    <validateToken><token>{escape(token)}</token></validateToken>
  </soap:Body>
</soap:Envelope>'''
    response = requests.post(f"{SERVICES['auth']}/AuthService",
                             data=soap_request.encode('utf-8'),
                             headers={'Content-Type': 'text/xml'},
                             timeout=TIMEOUT)
    # Vrai seulement si AuthService repond explicitement valid=true :
    # un <Fault>, valid=false ou un champ absent donnent faux
    name, body = parse_soap_request(response.content)
    return name == 'validateTokenResponse' and body.findtext('valid') == 'true'


if __name__ == '__main__':
    app.run(port=8080)
