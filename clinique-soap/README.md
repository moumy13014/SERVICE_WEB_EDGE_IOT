# Clinique médicale — Services Web SOAP

Cinq services SOAP (Flask) derrière un Gateway SOAP-à-SOAP, avec une base SQLite (SQLAlchemy) et des mots de passe hachés avec bcrypt.

| Programme | Port | Rôle |
|---|---|---|
| `gateway/gateway.py` | 8080 | point d'entrée unique, vérifie le jeton, relaie |
| `services/auth_service.py` | 8081 | connexion, validation du jeton |
| `services/billing_service.py` | 8082 | factures |
| `services/appointment_service.py` | 8083 | rendez-vous |
| `services/patient_service.py` | 8084 | patients |
| `services/medical_record_service.py` | 8085 | dossiers médicaux |

`common/soap_utils.py` est le fichier fourni ; c'est le seul qui lit le XML.

Les petites fonctions `DemandeInvalide`, `lire_texte`, `lire_entier`, `lire_date` et `utilisateur_courant` sont recopiées dans les quatre services métier, pour que chaque service reste autonome.

## Installation

```bash
python -m venv venv
venv\Scripts\activate          # Windows
source venv/bin/activate       # macOS / Linux
pip install -r requirements.txt
```

SQLAlchemy est en `>=2.0` et non en `==2.0.23`, parce que la version 2.0.23 plante sous Python 3.13.

## Base de données et lancement

Toutes les commandes se lancent depuis la racine `clinique-soap/`.

```bash
python database/init_data.py   # recrée database/clinic.db (marche aussi : cd database && python init_data.py)
```

Ensuite, un terminal par programme (avec le venv activé) :

```bash
python -m services.auth_service
python -m services.billing_service
python -m services.appointment_service
python -m services.patient_service
python -m services.medical_record_service
python -m gateway.gateway
```

## Comptes de test

| username | mot de passe | rôle | nom | id |
|---|---|---|---|---|
| admin | admin123 | admin | Paul Admin | userId 1 |
| doctor1 | doctor123 | doctor | Jean Martin | userId 2, doctorId 1 |
| doctor2 | doctor123 | doctor | Sophie Dubois | userId 3, doctorId 2 |
| patient1 | patient123 | patient | Alice Bernard | userId 4, patientId 1 |
| patient2 | patient123 | patient | Lucas Moreau | userId 5, patientId 2 |
| patient3 | patient123 | patient | Emma Petit | userId 6, patientId 3 |

Rendez-vous fournis :

| N° | Patient | Médecin | Date | Statut |
|---|---|---|---|---|
| 1 | patient1 | doctor1 | 2025-11-20 10:00–10:30 | scheduled (exemple 9.2) |
| 2 | patient2 | doctor1 | 2027-03-01 11:00–11:30 | scheduled |
| 3 | patient2 | doctor2 | 2027-03-02 09:00–09:30 | cancelled |
| 4 | patient3 | doctor2 | 2026-11-20 14:00–14:30 | completed, facture 1 payée |

## Opérations

Toutes les requêtes passent par `POST http://127.0.0.1:8080/Gateway`. Sauf `login`, chacune porte le jeton dans `<AuthToken>` du Header SOAP. Les identifiants sont des entiers et les dates sont au format `AAAA-MM-JJTHH:MM:SS`, sans fuseau.

| Opération | Entrées | Sorties | Erreurs | Droits |
|---|---|---|---|---|
| `login` | username, password | token, userId, role, firstName, lastName | AuthFailed 401, paramètre manquant 400 | tout le monde |
| `validateToken` | token | valid, userId, role | aucune : `valid=false` si le jeton est faux | appelée par les services |
| `createAppointment` | patientId, doctorId, startTime, endTime, reason (peut être vide) | appointmentId, status | Client 400 (paramètre, patient ou médecin introuvable, fin avant début, créneau passé, créneau pris), AccessDenied | admin ; patient pour lui-même ; médecin pour son agenda |
| `getAppointment` | appointmentId | appointmentId, patientId, doctorId, patientName, doctorName, startTime, endTime, status, reason | Client 400, AccessDenied | le patient, son médecin, admin |
| `listAppointments` | doctorId et patientId, facultatifs | `<appointments>` de `<appointment>` (format 9.2) ; liste vide possible | Client 400, AccessDenied si on demande les données d'un autre | patient : les siens ; médecin : son agenda ; admin : tout |
| `cancelAppointment` | appointmentId | appointmentId, status=cancelled (peut être rappelée) | Client 400, AccessDenied | le patient, son médecin, admin |
| `createInvoice` | appointmentId, amount (> 0) | invoiceId, status=pending | AccessDenied, Client 400 (montant, rendez-vous introuvable ou annulé, facture déjà faite) | admin |
| `getInvoice` | invoiceId | invoiceId, appointmentId, amount (2 décimales), status, createdAt, paidAt | Client 400, AccessDenied | admin ; patient pour ses factures |
| `registerPatient` | username, password, email, firstName, lastName, dateOfBirth ; facultatifs : gender, address, phone, emergencyContact, insuranceNumber, bloodType, allergies | patientId, userId | Client 400 (paramètre, mot de passe > 72 octets, username ou email déjà pris), AccessDenied | admin |
| `getPatient` | patientId | patientId, userId, firstName, lastName, email, dateOfBirth, gender, address, phone, emergencyContact, insuranceNumber, bloodType, allergies | Client 400, AccessDenied | le patient, ses médecins, admin |
| `addMedicalEntry` | patientId, diagnosis, notes (facultatif) ; doctorId pour l'admin | recordId | Client 400, AccessDenied | médecin pour ses patients ; admin avec un doctorId existant |
| `getMedicalRecord` | patientId | des `<entry>` répétés (id, doctorName, diagnosis, notes, createdAt) ; dossier vide possible | Client 400, AccessDenied | le patient, ses médecins, admin |

Codes d'erreur communs :

| Cas | faultcode | HTTP |
|---|---|---|
| XML mal formé, opération inconnue, paramètre faux ou manquant, refus métier | `Client` | 400 |
| jeton absent, faux ou expiré | `Client` « Invalid or missing token » | 401 |
| mauvais identifiants | `Client.AuthFailed` « Identifiants invalides » | 401 |
| droits insuffisants | `Client.AccessDenied` | 500 (valeur par défaut de `soap_fault`) |
| service injoignable, erreur interne | `Server` | 500 |

## Choix de conception

- **[COURS] Style RPC.** Chaque service a une seule route POST. L'opération est l'élément du Body, puis un `if/elif` appelle une fonction `handle_` par opération.
- **[COURS] Échappement.** Le texte venu de l'utilisateur ou de la base est échappé une seule fois (`xml.sax.saxutils.escape`) avant d'entrer dans la réponse.
- **[COURS] Défense en profondeur.** Le Gateway vérifie le jeton. Chaque service métier le revérifie lui-même auprès d'AuthService (`validateToken`), puis contrôle les droits. Seul AuthService lit la table `session_tokens`.
- **[COURS] Identifiants séparés.** `patient_id` n'est pas `user_id` : on passe toujours par la table `patients` ou `doctors`.
- **[CHOIX] Jeton.** C'est un UUID v4, valable 2 heures et enregistré en base.
- **[CHOIX] Mot de passe.** Au-delà de 72 octets (la limite de bcrypt), `login` répond comme pour un mauvais mot de passe et `registerPatient` renvoie `Client`.
- **[CHOIX] Créneau occupé.** Un créneau est pris si `nouveau_debut < ancien_fin` et `nouveau_fin > ancien_debut`, pour le médecin comme pour le patient. Les rendez-vous annulés ne bloquent pas, et deux créneaux qui se touchent (10:00–10:30 puis 10:30–11:00) sont acceptés.
- **[CHOIX] Patient suivi.** Un médecin « suit » un patient s'ils ont au moins un rendez-vous non annulé ensemble.
- **[CHOIX] Factures.** L'admin les voit toutes, le patient voit les siennes, le médecin n'en voit aucune.
- **[CHOIX] Ordre des contrôles.** Pour `createAppointment` : champs, existence, droits, dates, créneau. Pour `createInvoice` : droits d'abord, puis paramètres, montant, rendez-vous, facture existante.

## Exemples avec curl

L'en-tête `Content-Type: text/xml` est obligatoire, sinon Flask ne lit pas le corps de la requête. Les exemples sont écrits pour bash (macOS / Linux, ou Git Bash sous Windows).

Connexion :

```bash
curl -X POST http://127.0.0.1:8080/Gateway -H "Content-Type: text/xml" -d '<?xml version="1.0" encoding="UTF-8"?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
  <soap:Body>
    <login><username>patient1</username><password>patient123</password></login>
  </soap:Body>
</soap:Envelope>'
```

Appel avec le jeton reçu :

```bash
curl -X POST http://127.0.0.1:8080/Gateway -H "Content-Type: text/xml" -d '<?xml version="1.0" encoding="UTF-8"?>
<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
  <soap:Header><AuthToken>COLLER_LE_JETON_ICI</AuthToken></soap:Header>
  <soap:Body>
    <createAppointment>
      <patientId>1</patientId><doctorId>1</doctorId>
      <startTime>2027-12-15T14:00:00</startTime><endTime>2027-12-15T14:30:00</endTime>
      <reason>Suivi</reason>
    </createAppointment>
  </soap:Body>
</soap:Envelope>'
```

L'exemple 9.3 de l'énoncé utilise le 15 décembre 2025, une date déjà passée. Il faut prendre une date future, sinon le service répond « Le creneau est dans le passe ».
