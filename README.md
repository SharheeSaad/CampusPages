# CampusPages

**Demand-driven course book supply and peer resale platform with syllabus matching and inventory forecasting.**

---

## 1. Project Overview
CampusPages is an academic web platform designed to streamline course textbook acquisition and circular book reuse at UCSI University Bangladesh. The system links instructor-confirmed course booklists directly to student demand forecasts, offers single-step semester bundle reservations with cryptographic QR pickup passes, and provides a peer-to-peer (P2P) resale pipeline for senior students with on-campus counter verification and automated seller payouts.

---

## 2. Team Members & Contributions
* **Sharhee Saad Imam** (ID: `1702400203`) — Architecture, Backend, Database & Repository Lead
* **Amaan Ahmad** (ID: `1702300064`) — Survey Research, UI/UX & Documentation
* **Md. Aminur Rahman Eusha** (ID: `1702400154`) — Testing, Quality Assurance & Data Modeling

---

## 3. Repository Structure
```text
CampusPages/
├── database/                # MySQL 8.0 3NF schema.sql (14 tables + triggers) and seed.sql
├── diagrams/                # Context Diagram, DFD Level 0, ERD, and Flowchart exports
├── docs/                    # SRS, Data Dictionary, Normalization Analysis, Survey, Traceability Matrix
├── src/                     # Flask Backend Application
│   ├── app.py               # Application factory, live MySQL state API & page routing
│   ├── db.py                # PyMySQL connection manager & schema/seed initializer
│   ├── routes/              # Modular Flask Blueprints
│   │   ├── auth.py          # FR-01: Login, auto-provisioning, RBAC decorators & logout
│   │   ├── catalogue.py     # FR-02, FR-10: Academic catalog, bundles & cohort recommendations
│   │   ├── reservations.py  # FR-03..FR-09: Bundle/book/used reservations, waitlist, sell-back, QR slips
│   │   ├── instructor.py    # FR-11: Faculty syllabus adoption & enrolment submission
│   │   └── admin.py         # FR-12..FR-17: Forecast, catalog/restock, intake, POS pickup, payouts, dashboard
│   └── services/            # Shared backend services
│       └── qr_service.py    # Cryptographic token generation & SVG/PNG QR code rendering
├── tests/                   # Automated unittest integration suite (MySQL-backed)
│   ├── test_phase3_core.py
│   ├── test_auth_and_full_wiring.py
│   └── test_srs_endpoints_and_fixes.py
├── website/                 # Frontend UI (Served directly by Flask)
│   ├── login.html           # Dedicated login page (/login)
│   ├── index.html           # Student & Faculty portal (/)
│   ├── admin.html           # Dedicated Store Admin console (/admin)
│   ├── css/styles.css       # Custom animations, dark mode & print styles
│   └── js/app.js            # Interactive client controller wired to Flask + MySQL APIs
├── .env.example             # Environment configuration template
├── .gitignore               # Git ignore rules for Python, virtual environments, and secrets
├── requirements.txt         # Python dependencies
└── run.py                   # Primary application entry point
```

---

## 4. Prerequisites
* **Python:** 3.11 or newer
* **MySQL:** Community Server 8.0.16 or newer (with `CHECK` constraints and triggers enabled)

---

## 5. Setup & Running Locally

1. **Create and activate a virtual environment:**
   ```powershell
   python -m venv venv
   .\venv\Scripts\Activate.ps1
   ```
   *(On macOS/Linux: `source venv/bin/activate`)*

2. **Install Python dependencies:**
   ```powershell
   pip install -r requirements.txt
   ```

3. **Configure environment variables:**
   Copy `.env.example` to `.env` and update `DB_PASSWORD` with your MySQL root password:
   ```powershell
   copy .env.example .env
   ```

4. **Initialize and seed the MySQL database (`campuspages_db`):**
   ```powershell
   python src/db.py
   ```

5. **Start the Flask server:**
   ```powershell
   python run.py
   ```

6. **Open in your browser:**
   Visit **[http://127.0.0.1:5000](http://127.0.0.1:5000)** (automatically redirects to `/login`).

---

## 6. Demo Credentials & Login Rules

| Role | Login ID | Password | Portal Destination |
| :--- | :--- | :--- | :--- |
| **Store Owner / Admin** | `admin` | `admin` | `/admin` (Dedicated Admin Console) |
| **Faculty / Instructor** | `1800001` | `123` | `/` (Faculty Syllabus Portal) |
| **Senior Student (Seller)** | `1702400001` | `123` | `/` (Student Catalog & Resale Portal) |
| **Junior Student (Buyer)** | `1702500002` | `123` | `/` (Student Catalog & Bundle Portal) |

* **Dynamic Auto-Provisioning:** Any valid Student ID starting with `170` (4–10 digits, password `123`) or Faculty ID starting with `180` (4–10 digits, password `123`) is automatically provisioned into the MySQL `users` table on first login.

---

## 7. Automated Tests
Run the full MySQL-backed integration test suite:
```powershell
python -m unittest discover -s tests -v
```
