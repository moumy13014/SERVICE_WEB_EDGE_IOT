"""
billing_service.py - BillingService REST (port 8082).

POST /invoices      : creer la facture d'un rendez-vous (201 + Location)
GET  /invoices/{id} : lire une facture
"""
from threading import Lock
from typing import Annotated

from fastapi import Depends, FastAPI, Header, Request, Response
from pydantic import BaseModel, Field

from common.rest_utils import (ApiError, current_user, install_error_handlers,
                               problem)
from database.models import Appointment, Invoice, SessionLocal

# Au-dela de cette limite, SQLite plante (erreur 500) ; ici on obtient un 422
Identifiant = Annotated[int, Field(gt=0, lt=2**63)]


def entetes_internes(x_user_id: Annotated[Identifiant | None, Header()] = None,
                     x_user_role: Annotated[str | None, Header()] = None):
    """Declare les en-tetes X-User-* pour pouvoir les saisir dans /docs."""


# redirect_slashes=False : sinon "/invoices/" repond 307 vers l'adresse
# interne du service, que le client ne doit pas connaitre
app = FastAPI(title="BillingService", redirect_slashes=False,
              dependencies=[Depends(entetes_internes)])
install_error_handlers(app)


@app.exception_handler(Exception)
async def erreur_interne(request: Request, exc: Exception):
    # rest_utils ne couvre pas les bugs : sans ceci, un 500 sort en texte brut
    return problem(500, "Erreur interne", "Le service a rencontre un probleme")


# Verifier qu'il n'y a pas deja de facture puis l'enregistrer doit etre une
# seule etape : sans verrou, deux demandes simultanees en creeraient deux
verrou = Lock()


class InvoiceCreate(BaseModel):
    appointmentId: Identifiant
    # amount <= 0 -> 422 automatique ; allow_inf_nan=False : sans cela,
    # Infinity passe et la reponse plante
    amount: float = Field(gt=0, allow_inf_nan=False)


def to_json(invoice):
    return {"invoiceId": invoice.id, "appointmentId": invoice.appointment_id,
            "amount": invoice.amount, "status": invoice.status}


def check_access(user, invoice):
    """L'admin voit tout, le patient ses factures, le medecin aucune."""
    if user["role"] == "admin":
        return
    if user["role"] == "patient" and invoice.appointment.patient.user_id == user["id"]:
        return
    raise ApiError(403, "Acces refuse", "Cette facture ne vous est pas accessible")


@app.post("/invoices", status_code=201,
          responses={403: {"description": "Seul l'admin facture"},
                     404: {"description": "Rendez-vous introuvable"},
                     409: {"description": "Rendez-vous annule ou deja facture"},
                     422: {"description": "Donnees invalides"}})
def create_invoice(data: InvoiceCreate, request: Request, response: Response):
    """Cree la facture d'un rendez-vous (admin seulement)."""
    user = current_user(request)
    # 1. le sujet confie la facturation a l'administrateur
    if user["role"] != "admin":
        raise ApiError(403, "Acces refuse", "Seul l'administrateur peut facturer")
    # 2. un montant en euros a au plus deux decimales (pas de 0,001 EUR)
    if round(data.amount, 2) != data.amount:
        raise ApiError(422, "Montant invalide", "Au plus deux decimales")

    with verrou, SessionLocal() as db:
        # 3. le rendez-vous existe
        appointment = db.get(Appointment, data.appointmentId)
        if appointment is None:
            raise ApiError(404, "Rendez-vous introuvable",
                           f"Aucun rendez-vous {data.appointmentId}")
        # 4. et 5. un rendez-vous non annule, une seule facture
        if appointment.status == "cancelled":
            raise ApiError(409, "Rendez-vous annule",
                           "Un rendez-vous annule ne se facture pas")
        if db.query(Invoice).filter_by(appointment_id=appointment.id).first():
            raise ApiError(409, "Deja facture",
                           "Ce rendez-vous a deja une facture")

        invoice = Invoice(appointment_id=appointment.id, amount=data.amount,
                          status="pending")
        db.add(invoice)
        db.commit()
        response.headers["Location"] = f"/api/invoices/{invoice.id}"
        return to_json(invoice)


@app.get("/invoices/{invoice_id}",
         responses={403: {"description": "Facture d'un autre"},
                    404: {"description": "Facture introuvable"},
                    422: {"description": "Identifiant invalide"}})
def get_invoice(invoice_id: Identifiant, request: Request):
    """Renvoie une facture."""
    user = current_user(request)
    with SessionLocal() as db:
        invoice = db.get(Invoice, invoice_id)
        if invoice is None:
            raise ApiError(404, "Facture introuvable", f"Aucune facture {invoice_id}")
        check_access(user, invoice)
        return to_json(invoice)
