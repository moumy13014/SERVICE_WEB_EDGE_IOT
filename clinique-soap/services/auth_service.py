"""
auth_service.py - AuthService SOAP (port 8081).

Operations : login, validateToken.
Lancement depuis la racine du projet :  python -m services.auth_service
"""
from xml.sax.saxutils import escape

from flask import Flask, request

from common.soap_utils import parse_soap_request, soap_fault, soap_response
from database.models import SessionLocal, SessionToken, User

app = Flask(__name__)


class DemandeInvalide(Exception):
    """La demande du client est en cause : devient un <Fault> Client."""


def lire_texte(body, nom):
    elem = body.find(nom)
    if elem is None or elem.text is None or not elem.text.strip():
        raise DemandeInvalide(f"Parametre obligatoire manquant : {nom}")
    return elem.text.strip()


@app.route('/AuthService', methods=['POST'])
def auth_service():
    try:
        operation, body = parse_soap_request(request.data)
    except Exception:
        return soap_fault("Client", "Enveloppe SOAP invalide", 400)

    try:
        if operation == 'login':
            return handle_login(body)
        elif operation == 'validateToken':
            return handle_validate_token(body)
        return soap_fault("Client", f"Operation inconnue : {escape(operation)}", 400)
    except DemandeInvalide as erreur:
        return soap_fault("Client", escape(str(erreur)), 400)
    except Exception:
        app.logger.exception("Erreur interne")
        return soap_fault("Server", "Erreur interne du service", 500)


def handle_login(body):
    username = lire_texte(body, 'username')
    password = lire_texte(body, 'password')

    # bcrypt ne lit que 72 octets ; les versions recentes plantent au-dela
    if len(password.encode('utf-8')) > 72:
        return soap_fault("Client.AuthFailed", "Identifiants invalides", 401)

    with SessionLocal() as db:
        user = db.query(User).filter_by(username=username).first()
        if user is None or not user.check_password(password):
            return soap_fault("Client.AuthFailed", "Identifiants invalides", 401)

        token = SessionToken.create_token(user.id)
        db.add(token)
        db.commit()
        return soap_response('login', {
            'token': token.token,
            'userId': user.id,
            'role': user.role,
            'firstName': escape(user.first_name),
            'lastName': escape(user.last_name),
        })


def handle_validate_token(body):
    # Un jeton refuse n'est pas une erreur du service : on repond valid=false
    token = lire_texte(body, 'token')
    with SessionLocal() as db:
        session = db.query(SessionToken).filter_by(token=token).first()
        if session is None or not session.is_valid():
            return soap_response('validateToken',
                                 {'valid': 'false', 'userId': '', 'role': ''})
        return soap_response('validateToken', {
            'valid': 'true',
            'userId': session.user_id,
            'role': session.user.role,
        })


if __name__ == '__main__':
    app.run(port=8081)
