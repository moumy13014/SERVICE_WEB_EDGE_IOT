"""
init_data.py - (Re)cree database/clinic.db et y insere des donnees de test.

Lancement, au choix :
    python database/init_data.py          (depuis la racine du projet)
    cd database && python init_data.py

ATTENTION : la base est entierement reinitialisee a chaque execution.
"""
import os
import sys
from datetime import date, datetime

# Permet les deux lancements : la racine du projet doit etre dans le chemin
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database.models import (Appointment, Base, Doctor, Invoice,
                             MedicalRecord, Patient, SessionLocal, User,
                             engine)

# Ordre impose par le sujet : patient1 doit avoir le userId 4
# (username, mot de passe, role, prenom, nom, email)
USERS = [
    ("admin",    "admin123",   "admin",   "Paul",   "Admin",    "admin@clinique.fr"),
    ("doctor1",  "doctor123",  "doctor",  "Jean",   "Martin",   "j.martin@clinique.fr"),
    ("doctor2",  "doctor123",  "doctor",  "Sophie", "Dubois",   "s.dubois@clinique.fr"),
    ("patient1", "patient123", "patient", "Claire", "Lefevre",  "claire.lefevre@mail.fr"),
    ("patient2", "patient123", "patient", "Lucas",  "Moreau",   "lucas.moreau@mail.fr"),
    ("patient3", "patient123", "patient", "Emma",   "Petit",    "emma.petit@mail.fr"),
]

DOCTORS = {  # username -> (specialite, numero RPPS)
    "doctor1": ("Cardiologie", "RPPS-10001"),
    "doctor2": ("Medecine generale", "RPPS-10002"),
}

PATIENTS = {  # username -> infos patient
    "patient1": dict(date_of_birth=date(1990, 4, 12), gender="F",
                     address="12 rue de la Paix, Marseille", phone="0601020304",
                     insurance_number="2900475123456", blood_type="A+",
                     allergies="Penicilline"),
    "patient2": dict(date_of_birth=date(1985, 9, 3), gender="M",
                     address="5 avenue du Prado, Marseille", phone="0605060708",
                     insurance_number="1850913123456", blood_type="O-"),
    "patient3": dict(date_of_birth=date(2001, 1, 25), gender="F",
                     address="8 cours Mirabeau, Aix-en-Provence", phone="0609080706",
                     insurance_number="2010113123456", blood_type="B+"),
}


def dt(text):
    return datetime.fromisoformat(text)


def main():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    with SessionLocal() as db:
        users = {}
        for username, pwd, role, first, last, email in USERS:
            user = User(username=username, role=role, first_name=first,
                        last_name=last, email=email)
            user.set_password(pwd)                      # hash bcrypt
            db.add(user)
            users[username] = user
        db.flush()

        doctors = {}
        for username, (spec, licence) in DOCTORS.items():
            doctors[username] = Doctor(user_id=users[username].id,
                                       specialization=spec,
                                       license_number=licence)
            db.add(doctors[username])

        patients = {}
        for username, info in PATIENTS.items():
            patients[username] = Patient(user_id=users[username].id, **info)
            db.add(patients[username])
        db.flush()

        d1, d2 = doctors["doctor1"], doctors["doctor2"]
        p1, p2, p3 = patients["patient1"], patients["patient2"], patients["patient3"]

        # Exactement 6 rendez-vous : celui du test 9.3 du sujet aura le n° 7.
        # Le 12/01/2027 de 14 h a 14 h 30 reste libre pour ce test.
        # patient1 en a 3, pour pouvoir montrer la pagination.
        appointments = [
            Appointment(patient_id=p1.id, doctor_id=d1.id,
                        start_time=dt("2026-11-10T09:00:00"),
                        end_time=dt("2026-11-10T09:30:00"),
                        status="completed", reason="Consultation de routine"),
            Appointment(patient_id=p1.id, doctor_id=d1.id,
                        start_time=dt("2027-02-03T10:00:00"),
                        end_time=dt("2027-02-03T10:30:00"),
                        status="scheduled", reason="Controle tensionnel"),
            Appointment(patient_id=p1.id, doctor_id=d2.id,
                        start_time=dt("2027-03-15T11:00:00"),
                        end_time=dt("2027-03-15T11:30:00"),
                        status="scheduled", reason="Certificat sportif"),
            Appointment(patient_id=p2.id, doctor_id=d1.id,
                        start_time=dt("2027-01-20T09:00:00"),
                        end_time=dt("2027-01-20T09:30:00"),
                        status="scheduled", reason="Douleurs thoraciques"),
            Appointment(patient_id=p2.id, doctor_id=d2.id,
                        start_time=dt("2026-12-01T14:00:00"),
                        end_time=dt("2026-12-01T14:30:00"),
                        status="completed", reason="Syndrome grippal"),
            Appointment(patient_id=p3.id, doctor_id=d2.id,
                        start_time=dt("2027-02-10T16:00:00"),
                        end_time=dt("2027-02-10T16:30:00"),
                        status="cancelled", reason="Vaccination"),
        ]
        db.add_all(appointments)
        db.flush()

        # Exactement 2 factures, sur les rendez-vous termines (jamais sur un
        # annule) : la prochaine aura le n° 3, comme dans le sujet.
        db.add_all([
            Invoice(appointment_id=appointments[0].id, amount=50.0,
                    status="paid", paid_at=dt("2026-11-10T09:45:00")),
            Invoice(appointment_id=appointments[4].id, amount=25.0,
                    status="pending"),
            MedicalRecord(patient_id=p1.id, doctor_id=d1.id,
                          diagnosis="Hypertension arterielle legere",
                          notes="Controle tensionnel dans 3 mois"),
            MedicalRecord(patient_id=p2.id, doctor_id=d2.id,
                          diagnosis="Syndrome grippal",
                          notes="Repos 5 jours"),
        ])
        db.commit()

    print(f"Base initialisee : {engine.url.database}")
    print("Comptes de test (username / mot de passe / role) :")
    for username, pwd, role, first, last, _ in USERS:
        print(f"  {username:<9} / {pwd:<11} / {role:<7}  {first} {last}")


if __name__ == "__main__":
    main()
