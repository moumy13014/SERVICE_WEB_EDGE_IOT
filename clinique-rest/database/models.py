"""
models.py - Modele de donnees SQLAlchemy de la clinique (SQLite).

Meme schema que le projet SOAP, donne en section 6 du sujet : users, doctors,
patients, appointments, medical_records, session_tokens, invoices.
Tous les services REST partagent la meme base : database/clinic.db.
"""
import os
import uuid
from datetime import datetime, timedelta

import bcrypt
from sqlalchemy import (Column, Date, DateTime, Float, ForeignKey, Integer,
                        String, Text, create_engine, event)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

# Chemin absolu : la base est la meme quel que soit le dossier de lancement
DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clinic.db")

engine = create_engine(f"sqlite:///{DB_PATH}",
                       connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
Base = declarative_base()

TOKEN_LIFETIME_HOURS = 2


@event.listens_for(engine, "connect")
def _sqlite_pragmas(dbapi_connection, _record):
    """Active les cles etrangeres (desactivees par defaut dans SQLite)."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


# ---------------------------------------------------------------- Users
class User(Base):
    """Table centrale : patients, medecins et administrateurs."""
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String(100), unique=True, nullable=False)
    password = Column(String(200), nullable=False)       # hash bcrypt
    role = Column(String(50), nullable=False)            # patient|doctor|admin
    email = Column(String(200), unique=True, nullable=False)
    first_name = Column(String(100), nullable=False)
    last_name = Column(String(100), nullable=False)
    created_at = Column(DateTime, default=datetime.now)

    doctor = relationship("Doctor", back_populates="user", uselist=False)
    patient = relationship("Patient", back_populates="user", uselist=False)

    def set_password(self, password):
        """Hash le mot de passe avec bcrypt (jamais de mot de passe en clair)."""
        salt = bcrypt.gensalt()
        self.password = bcrypt.hashpw(
            password.encode("utf-8"), salt
        ).decode("utf-8")

    def check_password(self, password):
        """Verifie le mot de passe."""
        return bcrypt.checkpw(
            password.encode("utf-8"),
            self.password.encode("utf-8")
        )

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"


# ---------------------------------------------------------------- Doctors
class Doctor(Base):
    __tablename__ = "doctors"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True,
                     nullable=False)
    specialization = Column(String(100))
    license_number = Column(String(50), unique=True)

    user = relationship("User", back_populates="doctor")
    appointments = relationship("Appointment", back_populates="doctor")


# ---------------------------------------------------------------- Patients
class Patient(Base):
    __tablename__ = "patients"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), unique=True,
                     nullable=False)
    date_of_birth = Column(Date, nullable=False)
    gender = Column(String(20))
    address = Column(Text)
    phone = Column(String(30))
    emergency_contact = Column(String(200))
    insurance_number = Column(String(50))
    blood_type = Column(String(5))
    allergies = Column(Text)

    user = relationship("User", back_populates="patient")
    appointments = relationship("Appointment", back_populates="patient")
    medical_records = relationship("MedicalRecord", back_populates="patient")


# ---------------------------------------------------------------- Appointments
class Appointment(Base):
    __tablename__ = "appointments"

    id = Column(Integer, primary_key=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    doctor_id = Column(Integer, ForeignKey("doctors.id"), nullable=False)
    start_time = Column(DateTime, nullable=False)
    end_time = Column(DateTime, nullable=False)
    status = Column(String(20), default="scheduled")  # scheduled|cancelled|completed
    reason = Column(Text)
    notes = Column(Text)
    created_at = Column(DateTime, default=datetime.now)

    patient = relationship("Patient", back_populates="appointments")
    doctor = relationship("Doctor", back_populates="appointments")
    invoices = relationship("Invoice", back_populates="appointment")


# ---------------------------------------------------------------- Medical records
class MedicalRecord(Base):
    __tablename__ = "medical_records"

    id = Column(Integer, primary_key=True)
    patient_id = Column(Integer, ForeignKey("patients.id"), nullable=False)
    doctor_id = Column(Integer, ForeignKey("doctors.id"), nullable=False)
    diagnosis = Column(Text, nullable=False)
    notes = Column(Text)
    created_at = Column(DateTime, default=datetime.now)

    patient = relationship("Patient", back_populates="medical_records")
    doctor = relationship("Doctor")


# ---------------------------------------------------------------- Session tokens
class SessionToken(Base):
    __tablename__ = "session_tokens"

    id = Column(Integer, primary_key=True)
    token = Column(String(64), unique=True, nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.now)
    expires_at = Column(DateTime, nullable=False)

    user = relationship("User")

    @classmethod
    def create_token(cls, user_id, hours=TOKEN_LIFETIME_HOURS):
        """Cree un nouveau jeton opaque (UUID v4) avec expiration."""
        return cls(
            token=str(uuid.uuid4()),
            user_id=user_id,
            expires_at=datetime.now() + timedelta(hours=hours),
        )

    def is_valid(self):
        """Verifie que le jeton n'est pas expire."""
        return datetime.now() < self.expires_at


# ---------------------------------------------------------------- Invoices
class Invoice(Base):
    __tablename__ = "invoices"

    id = Column(Integer, primary_key=True)
    appointment_id = Column(Integer, ForeignKey("appointments.id"),
                            nullable=False)
    amount = Column(Float, nullable=False)
    status = Column(String(20), default="pending")   # pending|paid
    created_at = Column(DateTime, default=datetime.now)
    paid_at = Column(DateTime)

    appointment = relationship("Appointment", back_populates="invoices")
