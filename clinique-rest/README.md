# Clinique médicale — Services Web REST

Cinq services REST/JSON (FastAPI) derrière un Gateway, avec une base SQLite (SQLAlchemy) et des mots de passe hachés avec bcrypt. Les erreurs sortent au format Problem Details (`application/problem+json`) et les rendez-vous au format HAL.

| Programme | Port | Préfixe public |
|---|---|---|
| `gateway/gateway.py` | 8080 | `/api/...` (point d'entrée unique) |
| `services/auth_service.py` | 8081 | `/api/auth` |
| `services/billing_service.py` | 8082 | `/api/invoices` |
| `services/appointment_service.py` | 8083 | `/api/appointments` |
| `services/patient_service.py` (optionnel) | 8084 | `/api/patients` |
| `services/medical_record_service.py` (optionnel) | 8085 | `/api/records` |

`common/rest_utils.py` est le module fourni par l'énoncé, copié tel quel. Quelques petites fonctions (`Identifiant`, `entetes_internes`, `erreur_interne`, `medecin_suit`...) sont recopiées dans plusieurs services, pour que chacun reste lisible seul.

## Installation

```bash
python -m venv venv
venv\Scripts\activate          # Windows
source venv/bin/activate       # macOS / Linux
pip install -r requirements.txt
python database/init_data.py   # recrée database/clinic.db (marche aussi : cd database && python init_data.py)
```

## Lancement

**Arrêter d'abord le projet SOAP, qui utilise les mêmes ports.**

Depuis la racine `clinique-rest/`, un terminal par programme (avec le venv activé) :

```bash
uvicorn services.auth_service:app --port 8081
uvicorn services.billing_service:app --port 8082
uvicorn services.appointment_service:app --port 8083
uvicorn services.patient_service:app --port 8084
uvicorn services.medical_record_service:app --port 8085
uvicorn gateway.gateway:app --port 8080
```

Chaque service a sa page de test : `http://127.0.0.1:8083/docs` pour AppointmentService, par exemple. Les champs `x-user-id` et `x-user-role` y remplacent le Gateway.

## Comptes de test

| username | mot de passe | rôle | nom | identifiants |
|---|---|---|---|---|
| admin | admin123 | admin | Paul Admin | userId 1 |
| doctor1 | doctor123 | doctor | Jean Martin | userId 2, doctorId 1 |
| doctor2 | doctor123 | doctor | Sophie Dubois | userId 3, doctorId 2 |
| patient1 | patient123 | patient | Claire Lefevre | userId 4, patientId 1 |
| patient2 | patient123 | patient | Lucas Moreau | userId 5, patientId 2 |
| patient3 | patient123 | patient | Emma Petit | userId 6, patientId 3 |

La base contient 6 rendez-vous (dont 3 de patient1, un annulé, deux terminés) et 2 factures. Le prochain rendez-vous créé porte donc le n° 7, et la prochaine facture le n° 3, comme dans l'énoncé.

## Routes

Toutes passent par le Gateway avec `Authorization: Bearer <jeton>`, sauf `login`. Sans jeton valide, le Gateway répond 401. Un service arrêté donne 503.

| Verbe | URI | Rôle | Succès | Erreurs | Droits |
|---|---|---|---|---|---|
| POST | `/api/auth/login` | se connecter | 200 : token, userId, role, firstName, lastName | 401, 422 | tout le monde |
| GET | `/api/auth/validate` | identité du jeton | 200 : userId, role | 401 | tout porteur d'un jeton |
| POST | `/api/appointments` | créer un rendez-vous | 201 + Location, HAL | 403, 409 (créneau pris), 422 | patient pour lui, médecin dans son agenda, admin |
| GET | `/api/appointments/{id}` | lire un rendez-vous | 200, HAL (`cancel` si `scheduled`) | 404, puis 403, 422 | le patient, son médecin, admin |
| GET | `/api/appointments` | lister (`doctorId`, `patientId`, `page`, `size`) | 200 : total, page, size, items, `_links` | 422 | patient : les siens ; médecin : son agenda ; admin : tout |
| DELETE | `/api/appointments/{id}` | annuler | 204 (aussi la deuxième fois) | 404, 403, 409 (terminé), 422 | le patient, son médecin, admin |
| POST | `/api/invoices` | facturer un rendez-vous | 201 + Location : invoiceId, appointmentId, amount, status | 403, 404, 409 (annulé ou déjà facturé), 422 | admin |
| GET | `/api/invoices/{id}` | lire une facture | 200 : les 4 mêmes champs | 404, puis 403, 422 | admin ; patient pour les siennes |
| POST | `/api/patients` | créer un patient | 201 + Location, fiche sans mot de passe | 403, 409 (username ou email pris), 422 | admin |
| GET | `/api/patients/{id}` | lire une fiche | 200, sans mot de passe | 404, puis 403, 422 | le patient, ses médecins, admin |
| POST | `/api/records` | écrire au dossier | 201 + `Location: /api/records?patientId=...` | 403, 422 | médecin du patient ; admin avec un `doctorId` |
| GET | `/api/records?patientId=` | lire le dossier | 200 : total, items (vide possible) | 404, 403, 422 | le patient, ses médecins, admin |

## Choix de conception

Règles venues du cours **[COURS]** :

- `patient_id` n'est pas `user_id` : le Gateway donne un `user_id`, on passe par la table `patients` ou `doctors` avant de comparer.
- 4xx = la demande est en cause ; 5xx = le serveur a échoué. Une mauvaise saisie ne donne jamais 500 : les identifiants sont limités à `0 < id < 2**63`, les montants doivent être finis, et un mot de passe de plus de 72 octets est refusé sans faire planter bcrypt.
- Les messages d'erreur ne montrent ni trace Python ni nom de table.
- Créer un rendez-vous : droits (403), puis début dans le futur (422), puis créneau libre pour le médecin et aussi pour le patient (409).
- Chevauchement : `nouveau_debut < ancien_fin ET nouveau_fin > ancien_debut`. Un rendez-vous annulé ne bloque pas, et deux créneaux qui se touchent sont acceptés.
- Liste : `page` de 1 à 1 000 000 (1 par défaut), `size` de 1 à 100 (20 par défaut), tri par début puis id. Le lien `next` garde les filtres et disparaît sur la dernière page.
- Facture : seul l'admin facture (403) ; un rendez-vous annulé ou déjà facturé donne 409.

Choix faits là où ni l'énoncé ni le cours ne tranchent **[CHOIX]** :

- Patient ou médecin inexistant dans le corps d'une création : 422 (l'URI est bonne, c'est le contenu qui est faux).
- Liste : demander les rendez-vous d'un autre donne une liste vide, pas une erreur.
- `reason` est enregistré mais pas renvoyé, car l'exemple 4.6.1 ne le montre pas.
- Annuler un rendez-vous terminé : 409, puisque son lien `cancel` n'est pas proposé.
- Montant : au plus deux décimales (422 sinon).
- `GET /invoices/{id}` : l'admin voit tout, le patient ses factures, le médecin aucune.
- Un médecin « suit » un patient s'ils ont au moins un rendez-vous non annulé.
- `127.0.0.1` au lieu de `localhost` dans le Gateway : c'est l'adresse où uvicorn écoute.
- `redirect_slashes=False` dans les services : sinon `/api/appointments/` répondrait 307 avec l'adresse interne du service.
- Un verrou (`threading.Lock`) dans `create_appointment` et `create_invoice` : vérifier puis enregistrer devient une seule étape, et 12 demandes simultanées pour un même créneau ne créent qu'un rendez-vous.
- Dates sans fuseau (`NaiveDatetime`) : une date en `...Z` donne 422 au lieu de faire planter la comparaison avec l'heure actuelle.
- Les services n'écoutent que sur `127.0.0.1` : aucune autre machine ne peut leur envoyer de faux en-têtes `X-User-*`. Ne jamais ajouter `--host 0.0.0.0`.

### Corrections apportées au code de l'énoncé

Chaque correction est signalée par un commentaire « Correction n° ... » dans le code.

| N° | Problème dans l'énoncé | Correction | Fichier |
|---|---|---|---|
| 1 | Le Gateway ne transmettait jamais `Authorization` : `GET /api/auth/validate` répondait toujours 401 | le jeton est transmis, uniquement à AuthService | `gateway/gateway.py` |
| 2 | Le Gateway n'appelait pas `install_error_handlers` : `/foo` répondait `{"detail": "Not Found"}` | appel ajouté | `gateway/gateway.py` |
| 3 | Un service arrêté faisait planter le Gateway (500 en texte brut) | 503 en Problem Details (`appeler`) | `gateway/gateway.py` |
| 4 | `validate_token` renvoyait `None` pour toute erreur : une panne d'AuthService passait pour un mauvais jeton | 401 seulement si AuthService répond 401, sinon 503 | `gateway/gateway.py` |
| 5 | `create_token` créait le jeton sans l'enregistrer | `db.add` et `db.commit` dans `login` | `services/auth_service.py` |
| 6 | `to_hal` oubliait `startTime` et `endTime` | champs ajoutés, comme dans l'exemple 4.6.1 | `services/appointment_service.py` |
| 7 | `check_access` laissait passer un rôle inconnu | 403 si aucun cas ne correspond | `services/appointment_service.py` |

## Exemples avec curl

Sous PowerShell, écrire `curl.exe` au lieu de `curl`.

```bash
curl -i -X POST http://127.0.0.1:8080/api/auth/login \
  -H "Content-Type: application/json" \
  -d '{"username":"patient1","password":"patient123"}'

curl -i http://127.0.0.1:8080/api/appointments/2 \
  -H "Authorization: Bearer <jeton reçu>"
```

L'exemple 9.3 de l'énoncé est daté du 12 janvier 2027. Après cette date, il faut mettre une date future, sinon le service répond 422 « Creneau dans le passe ».

## Contrats OpenAPI

`openapi/auth.json`, `openapi/billing.json` et `openapi/appointments.json` sont exportés depuis les services lancés :

```bash
curl -s -o openapi/auth.json http://127.0.0.1:8081/openapi.json
curl -s -o openapi/billing.json http://127.0.0.1:8082/openapi.json
curl -s -o openapi/appointments.json http://127.0.0.1:8083/openapi.json
```

`-o` évite le `>` de PowerShell, qui écrit le fichier en UTF-16.

## Limites

- HTTP sans chiffrement : le jeton circule en clair.
- Un programme lancé sur la même machine peut appeler un service directement avec de faux en-têtes `X-User-*`.
- Le verrou ne vaut que pour un seul processus par service, ce qui est le cas ici.
