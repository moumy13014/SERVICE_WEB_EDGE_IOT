"""
soap_utils.py - Fonctions partagees par tous les services SOAP.
Fourni : vous n'avez pas besoin de reecrire cette logique.
"""
import xml.etree.ElementTree as ET
from flask import Response

SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"


def parse_soap_request(raw_data):
    """Analyse une requete SOAP entrante.

    Renvoie (nom_operation, element_operation) :
        operation, body = parse_soap_request(request.data)
        if operation == 'login':
            username = body.find('username').text
    """
    envelope = ET.fromstring(raw_data)
    body = envelope.find(f'.//{{{SOAP_NS}}}Body')
    operation_elem = body[0]
    operation_name = operation_elem.tag.split('}')[-1]
    return operation_name, operation_elem


def get_header_value(raw_data, tag_name):
    """Extrait une valeur du Header SOAP (ex. le AuthToken)."""
    envelope = ET.fromstring(raw_data)
    header = envelope.find(f'.//{{{SOAP_NS}}}Header')
    if header is None:
        return None
    elem = header.find(f'.//{tag_name}')
    return elem.text if elem is not None else None


def soap_response(operation_name, fields):
    """Construit une reponse SOAP a partir d'un dict de champs.

    Exemple :
        return soap_response('login',
            {'token': token, 'userId': 4, 'role': 'patient'})
    """
    parts = ''.join(f'<{k}>{v}</{k}>' for k, v in fields.items())
    xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<soap:Envelope xmlns:soap="{SOAP_NS}">
  <soap:Body>
    <{operation_name}Response>
      {parts}
    </{operation_name}Response>
  </soap:Body>
</soap:Envelope>'''
    return Response(xml, mimetype='text/xml')


def soap_fault(faultcode, faultstring, http_status=500):
    """Construit une reponse SOAP <Fault> (voir Chapitre 1)."""
    xml = f'''<?xml version="1.0" encoding="UTF-8"?>
<soap:Envelope xmlns:soap="{SOAP_NS}">
  <soap:Body>
    <soap:Fault>
      <faultcode>{faultcode}</faultcode>
      <faultstring>{faultstring}</faultstring>
    </soap:Fault>
  </soap:Body>
</soap:Envelope>'''
    return Response(xml, mimetype='text/xml', status=http_status)
