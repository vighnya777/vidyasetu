<div align="center">

<br />

# 🌿 VidyaSetu

### **Modern College Campus ERP & Digital Examination Platform**
*Built for Junior Colleges, Undergraduate, Postgraduate & Diploma Institutions — Fast, Transparent, Mobile-First, and 100% Self-Hosted.*

<br />

<p>
  <a href="https://vidyasetu-1z2y.onrender.com"><img src="https://img.shields.io/badge/Live_Demo-vidyasetu--1z2y.onrender.com-059669?style=for-the-badge&logo=render&logoColor=white" alt="Live Demo"></a>
  <a href="#quick-start"><img src="https://img.shields.io/badge/Python-3.11%2B-0D3B26?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.11+"></a>
  <a href="#modular-architecture"><img src="https://img.shields.io/badge/Flask-3.x_Modular_ERP-059669?style=for-the-badge&logo=flask&logoColor=white" alt="Flask 3.x"></a>
  <a href="#production-deployment"><img src="https://img.shields.io/badge/Database-Neon_PostgreSQL_%7C_SQLite-0D3B26?style=for-the-badge&logo=postgresql&logoColor=white" alt="PostgreSQL"></a>
  <a href="#security--rbac-architecture"><img src="https://img.shields.io/badge/Security-RBAC_%2B_OTP_%2B_Rate_Limit-F59E0B?style=for-the-badge&logoColor=black" alt="Security"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-1F2937?style=for-the-badge" alt="MIT License"></a>
</p>

<p>
  <a href="#interface-showcase"><strong>Screenshots</strong></a> &nbsp;&bull;&nbsp;
  <a href="#flagship-capabilities"><strong>Flagship Engines</strong></a> &nbsp;&bull;&nbsp;
  <a href="#security--rbac-architecture"><strong>Security & RBAC</strong></a> &nbsp;&bull;&nbsp;
  <a href="#complete-module-suite"><strong>Modules</strong></a> &nbsp;&bull;&nbsp;
  <a href="#design-system"><strong>Design System</strong></a> &nbsp;&bull;&nbsp;
  <a href="#integrations"><strong>Integrations</strong></a> &nbsp;&bull;&nbsp;
  <a href="#quick-start"><strong>Quick Start</strong></a> &nbsp;&bull;&nbsp;
  <a href="#production-deployment"><strong>Deploy</strong></a>
</p>

<br />

<table align="center">
  <tr>
    <td align="center" width="720">
      <sub><strong>OFFICIAL EMAIL INFRASTRUCTURE</strong></sub><br /><br />
      <a href="https://equivalent-alisa-spideyofficial777-c749c4c7.apps.mistral.run">
        <img src="https://img.shields.io/badge/MailSetu-Transactional_Email_API-059669?style=for-the-badge&logo=maildotru&logoColor=white" alt="MailSetu — Transactional Email API" height="36" />
      </a>
      <br /><br />
      <strong>Powering every OTP, admission confirmation, fee receipt &amp; official result alert in VidyaSetu.</strong><br />
      <sub>Reliable REST API &bull; Platform &amp; Custom SMTP Modes &bull; Built for Indian Developers &amp; Modern Campuses</sub>
      <br /><br />
      <a href="https://equivalent-alisa-spideyofficial777-c749c4c7.apps.mistral.run">
        <img src="https://img.shields.io/badge/Explore_MailSetu_%E2%86%92-0D3B26?style=flat-square" alt="Explore MailSetu" />
      </a>
    </td>
  </tr>
</table>

<br />

</div>

---

## Interface Showcase

> *All screenshots below are sanitized UI captures containing zero real student, staff, or personal data.*

<table>
  <tr>
    <td align="center" width="50%">
      <strong>Campus Public Home</strong><br /><br />
      <img src="docs/screenshots/01-home.png" alt="VidyaSetu Public Campus Home" width="100%" /><br />
      <sub>Forest Emerald &amp; Warm Ivory hero, programs overview, quick enquiry &amp; live campus highlights</sub>
    </td>
    <td align="center" width="50%">
      <strong>Unified Portal Login</strong><br /><br />
      <img src="docs/screenshots/02-login.png" alt="VidyaSetu Unified Login" width="100%" /><br />
      <sub>Rate-limited login with automatic account lockout, OTP elevation &amp; clean split-card UI</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <strong>Student Registration</strong><br /><br />
      <img src="docs/screenshots/03-register.png" alt="VidyaSetu Student Registration" width="100%" /><br />
      <sub>Self-service applicant onboarding with live username/email checks &amp; email OTP verification</sub>
    </td>
    <td align="center" width="50%">
      <strong>Live Camera QR &amp; RFID Attendance</strong><br /><br />
      <img src="docs/screenshots/04-qr-attendance.png" alt="VidyaSetu QR and RFID Attendance Scanner" width="100%" /><br />
      <sub>Responsive desktop &amp; mobile scanner supporting phone cameras plus USB barcode/RFID readers</sub>
    </td>
  </tr>
</table>

---

## Overview

**VidyaSetu** is an open-source, production-hardened **College Campus ERP** engineered in Python Flask. Designed around a **student-first college workflow**, it unifies admissions, attendance, proctored online MCQ tests, an official term/exam result announcement engine, UPI fee collection, campus operations, and automated WhatsApp & MailSetu email notifications inside one cohesive, self-contained portal.

No scattered spreadsheets. No paid SaaS lock-in. No fragile third-party CSS CDNs. Run one command and launch an entire digital campus.

| Pillar | What VidyaSetu Delivers Out of the Box |
| :--- | :--- |
| **Student-First College Architecture** | Purpose-built for Junior College, UG, PG, and Diploma campuses — students own their login, profile, results, fee receipts, and academic records directly. |
| **Official Result Announcement System** | Full lifecycle exam result publishing (`Draft → Published → Locked`) with **One-Student-At-A-Time** marks entry, configurable grade scales, strict publish validation, PDF mark sheets, and audited post-publish corrections. |
| **Proctored Online MCQ Engine** | Timed online exams with real-time tab-switch/focus violation logs in **IST**, device/browser telemetry, negative marking, class/student visibility rules, admin extra-attempt grants, and automated key-audit re-grading. |
| **Mobile-First Responsive Admin UI** | Every admin table converts into clean labeled cards on mobile (`≤768px`) with sticky headers/columns on desktop, off-canvas sidebar navigation, `44px` touch targets, in-page confirmation modals, and bottom-right flash toasts. |
| **Zero-Seed Auto-Bootstrap & Fast Cold Start** | Running `python3 run.py` or `gunicorn wsgi:app` automatically initializes schema, safe migrations, performance indexes, RBAC permissions, and feature switches — with a 1-query stamped fast path on subsequent restarts. |
| **Full Indian Campus Stack** | Native **Asia/Kolkata (IST)** timestamps everywhere, **MailSetu** transactional email API, **Self-Hosted UPI Payment Gateway**, **PostgreSQL `.sql` + JSON Backups**, and private loopback **WhatsApp Gateway**. |

---

## Flagship Capabilities

### Official Result Announcement System
A dedicated, audit-logged examination result engine separate from MCQ quizzes, engineered for zero-leak accuracy:

```mermaid
flowchart LR
    A["1. Create Session\nClass, Subjects, Grade Scale"] --> B["2. One-Student Marks Entry\nFocused Card · Autosave · AB/EX/Grace"]
    B --> C{"3. Validation Gate\n100% Students Complete?"}
    C -->|"Missing Marks"| B
    C -->|"All Verified"| D["4. Publish / Schedule\nAuto Rank, Topper, Division"]
    D --> E["5. Student Portal & PDF\nDashboard Banner · Trend Graph · Marksheet"]
    D --> F["6. Post-Publish Governance\nAudited Correction · Unpublish · Lock"]
```

- **One-Student-At-A-Time Focused Marks Entry (`/admin/results/<id>/marks`)**: Displays strictly one student's subject inputs on screen at a time to eliminate cross-row entry mistakes — complete with Previous/Next navigation, searchable sidebar & mobile jump dropdown, `"Only missing"` filter, completion ticks, `"Save & Next"`, debounced autosave with visible `Saved / Saving / Retry` state, unsaved-changes guard modal, and sticky mobile action bar.
- **Single Source of Truth for Grades & Counts**: One shared grade-scale engine (`A1:91+, A2:81+, ...` or custom percentage bands) powers live marks-entry previews, session analytics, student portals, and printable ReportLab PDF mark sheets identically. Reports cleanly separate **Official Results** from **Published MCQ Attempts**.
- **Zero Pre-Publish Leaks**: Before publication (or after unpublishing with a mandatory audit reason), students receive `404` on all result views and APIs — zero marks, ranks, or percentages ever leak.
- **Bulk Import & Export**: Download pre-filled CSV templates, bulk-upload CSV/Excel (`.xlsx`) with row-level error reports, or export full session backups anytime.

### Proctored Online MCQ Assessment Engine
- Timed assessments with configurable passing thresholds, negative marking, question/option shuffling, **subject management** (including Reasoning/GK and custom admin-managed subjects), and strict proctoring.
- **Server-Side Visibility & Archive Controls**: Assign tests to specific classes, selected students, or hide/archive them cleanly — archived tests immediately display as `Archived (Hidden)` in admin and vanish from student lists while preserving historical attempts.
- **Full Attempt Telemetry**: **Asia/Kolkata (IST)** timestamps across started/saved/submitted/violation timelines, parsed User-Agent device & browser details, accurate per-quiz attempt counters, and **Grant Extra Attempt** controls logged to `QuizAdminAuditLog`.

### Student Profile Self-Service & Admissions Linking
- **End-to-End Linked Onboarding**: Register → Verify Email OTP → Submit College Admission Form → Admin Approves → Student Portal automatically unlocks with Roll Number, Class, Attendance, Fees, ID Card, Study Materials, and MCQ Exams.
- **Two-Way Synced Profiles (`/profile` & `/admin/users/<id>`)**: Students update contact details, residential address, blood group, and a single **Emergency Contact (name + mobile)** while institutional records (Roll No, Class/Section, Admission No, GR No) stay locked to the college office.
- **Smart Profile Photos**: Server-side Pillow image verification & EXIF stripping, cache-busting, single circular hero/topbar avatars with dead-center initials fallback, profile completion metering, and one-click **Download My Profile (JSON)** data export.

### Reliable PostgreSQL & Portable Backups
- **Zero-500 Admin Backups (`/admin/settings/backup`)**: Exports a complete `.sql` dump via `pg_dump` (with a fast timeout cap) or automatically falls back to a streaming pure-Python schema + data `.sql` generator (`CREATE TABLE IF NOT EXISTS` + `INSERT ... ON CONFLICT DO NOTHING`) when `pg_dump` is unavailable on serverless hosts.
- **Honest Status Tracking**: Updates the `Last Backup` timestamp strictly after a verified download succeeds, logs failures with actionable error messages, and keeps **Portable JSON Snapshots** alongside Excel exports.

---

## Security & RBAC Architecture

```mermaid
flowchart LR
    V["Visitor on Campus Home (/)"] -->|"Apply / Portal"| G{"Authenticated?"}
    G -->|"No (302 + Toast)"| L["Unified Login (/auth/login)\nRate Limited + Account Lockout"]
    L -->|"New Student"| R["Register (/auth/register)\nLive Username & Email Check"]
    R --> L
    L -->|"Student"| S["Student Portal (/student)\nResults · MCQ · Profile · Fees"]
    L -->|"Staff / Admin"| H["Topbar Role Panel"]
    H -->|"6-Digit OTP (MailSetu / WhatsApp)"| E["Privilege Elevation (/auth/elevate)"]
    E -->|"Verified Session"| A["RBAC-Enforced Admin ERP (/admin/*)"]
```

- **Hidden Privileged Surface**: `/admin/*`, `/superadmin/*`, and `/teacher/*` return `404` for unauthenticated visitors and students — never exposing internal ERP routes.
- **Brute-Force & Abuse Protection**: Persistent database-backed rate limiting (`AuthRateLimit`) across login, OTP send/verify, and fee lookup endpoints, with automatic lockout timers and one-click Admin Unlock.
- **Settings-Controlled RBAC (`5 Roles × 15 Modules`) & 27 Feature Switches**: Inside **Admin → Settings (`/admin/settings/`)**, toggle any campus module, automation, or role permission live with immediate sidebar and server-side `403` enforcement.
- **Private Gateway Isolation**: Requests to `*.js`, `/whatsapp_gateway/*`, and `/api/*` are blocked at the Flask `@app.before_request` boundary (`404`), while the WhatsApp Gateway binds strictly to `127.0.0.1`.
- **Defense in Depth**: CSRF protection on all state-changing forms and JSON endpoints, Content-Security-Policy (CSP) headers, strict tenant isolation (`school_id`), and comprehensive `AuditLog` / `ProfileAuditLog` / `ResultAuditLog` / `QuizAdminAuditLog` trails.

---

## Complete Module Suite

### 1. Public Campus & Student Self-Service
- **Flagship College Home (`/`)**: Hero & Quick Enquiry, Institutional Metrics, Academic Programs (Junior College, Engineering & Science, Commerce & Management, Postgraduate & Diploma), 4-Step Paperless Admissions, Live Notices/Events/Achievers, and CMS pages (`/page/about`, `/page/facilities`).
- **Online Admissions (`/admissions/apply`) & Live Status Tracker (`/admissions/status`)**: Login-gated application submission with admin-managed college classes (FY/SY/TY, BSc, BCom, 11th/12th, etc.) and field-specific inline validation errors.
- **Public Result Lookup (`/results` & `/results/official`)**: Student Roll Number + Email OTP verification with instant PDF mark sheet download.
- **Online Fee Payment (`/pay-fees`)**: Roll Number + Student Email OTP verification, installment breakdown, self-hosted UPI checkout, and instant PDF receipts.
- **Student Portal (`/student`)**: Live official result announcement banner, academic progress trend chart, MCQ exams & scorecards, attendance, study materials (`/student/study-materials` alias supported), invoices, and profile self-service.

### 2. Core College ERP (`/admin/*`)

| Module | Key Capabilities |
| :--- | :--- |
| **Executive Dashboard** | IST-aware greeting, live admissions, daily attendance %, fee collection vs. dues, and automation counters |
| **Official Results** | Multi-session result management, one-student marks entry, CSV/Excel import, publish/schedule/unpublish/lock, PDF mark sheets |
| **Admissions & Enquiries** | Website enquiry intake, document verification, one-click approval linking directly to student portal `user_id` |
| **User & Student Directory** | Role filters, ban/unban, password reset, account unlock, CSV export, class/section rosters, and ID cards |
| **Academics & Timetables** | Admin-managed classes/programs, sections, custom subjects (incl. Reasoning/GK), faculty assignments, and PDF exports |
| **Attendance & Leave** | Daily student/staff attendance, responsive QR/RFID camera + USB scanner, leave requests, and Excel/PDF reports |
| **Fees & Finance** | Fee structures, installment invoices, online/offline receipts, UPI Gateway webhooks, expenses, and staff payroll |
| **Campus Operations** | Full Create/Edit/Delete with in-page modals for Transport routes & vehicles, Hostel blocks & rooms, HR staff, Events & Houses, Inventory, Library circulation, Front Desk, Health & Discipline |
| **Smart Suite (`/admin/smart/*`)** | QR/RFID Attendance, Proctored Online MCQ Quizzes, LMS Study Materials & Homework, At-Risk Analytics (attendance + low score rules), TC/Bonafide Certificates, Transport Alerts, Activity Fees |

---

## Design System

VidyaSetu ships with a 100% self-contained, zero-CDN-lock-in stylesheet (`app/static/css/vidyasetu.css`) and inline Lucide-style SVG icon macro library (`app/templates/macros/icons.html`).

| Swatch | Token | Hex | Usage |
| :---: | :--- | :--- | :--- |
| ![#0D3B26](https://img.shields.io/badge/%E2%96%88%E2%96%88%E2%96%88-0D3B26?style=flat-square&labelColor=0D3B26) | **Forest Emerald** | `#0D3B26` | Primary brand headers, sidebar, dark accents, hero avatars |
| ![#059669](https://img.shields.io/badge/%E2%96%88%E2%96%88%E2%96%88-059669?style=flat-square&labelColor=059669) | **Vibrant Emerald** | `#059669` | Primary CTAs, active indicators, success highlights |
| ![#F7F6F2](https://img.shields.io/badge/%E2%96%88%E2%96%88%E2%96%88-F7F6F2?style=flat-square&labelColor=F7F6F2) | **Warm Ivory** | `#F7F6F2` | Page canvas, subtle card surfaces, table striping |
| ![#F59E0B](https://img.shields.io/badge/%E2%96%88%E2%96%88%E2%96%88-F59E0B?style=flat-square&labelColor=F59E0B) | **Sunrise Amber** | `#F59E0B` | Warnings, pending states, draft/review status badges |

---

## Integrations

### [MailSetu](https://equivalent-alisa-spideyofficial777-c749c4c7.apps.mistral.run) Transactional Email API
Primary email engine (`POST {MAILSETU_API_URL}/v1/emails/send`) for OTP delivery, admission approvals, official result alerts, and fee notifications. Supports both `platform` mode and custom `smtp` mode, with direct SMTP and `MessageLog` mock fallbacks.

### Self-Hosted UPI Payment Gateway
Generates signed UPI checkout orders on `/pay-fees`, verifies webhook callbacks via HMAC (`UPI_GATEWAY_WEBHOOK_SECRET`), updates invoice balances atomically, and issues downloadable ReportLab PDF receipts.

### Private Loopback WhatsApp Gateway
Runs safely in **Mock Mode** out of the box with offline message queueing and Email/Bell fallback toggles. When the gateway reconnects, queued messages dispatch automatically with a per-message delivery log.

```bash
cd whatsapp_gateway
npm install
npm start
```

Open **Admin → Settings** (or `http://127.0.0.1:26031/api/status`), scan the QR code, set `WHATSAPP_GATEWAY_URL=http://127.0.0.1:26031` and `WHATSAPP_GATEWAY_API_KEY` in `.env`, and restart Flask.

---

<details>
<summary><strong>📂 View Modular Project Architecture</strong></summary>

<br />

```text
vidyasetu/
├── run.py                                  # Local development entrypoint
├── wsgi.py                                 # Gunicorn production WSGI entrypoint
├── requirements.txt                        # Python dependencies
├── .env.example                            # Environment variable template
├── LICENSE                                 # MIT License
├── .github/workflows/
│   └── update-copyright-year.yml           # Auto-updates README copyright year every Jan 1st UTC
├── docs/screenshots/                       # Sanitized, zero-PII UI screenshots
├── whatsapp_gateway/                       # Private loopback WhatsApp Node service
└── app/
    ├── __init__.py                         # Flask app factory, /healthz, CSP guards, IST filters & scheduler
    ├── core/
    │   ├── config/settings.py              # App, static caching, MailSetu, WhatsApp, UPI & SMTP config
    │   ├── security/                       # decorators.py (RBAC/OTP/Feature), rbac.py (5×15 matrix)
    │   └── runtime/                        # extensions.py, toggles.py (27 switches), bootstrap.py (stamped migrations & indexes)
    ├── models/
    │   ├── identity/core.py                # School, Role, User, AuditLog, ProfileAuditLog, OtpCode, AuthRateLimit
    │   ├── academic/                       # admissions.py, academics.py, attendance.py, exams.py
    │   ├── campus/                         # finance.py, operations.py, communication.py
    │   ├── smart/smart_suite.py            # OnlineQuiz, QuizAttempt, QuizAttemptGrant, QuizAdminAuditLog, LMS, QR
    │   └── results/                        # ResultSession, ResultSubject, StudentResultRecord, StudentSubjectMark, ResultAuditLog
    ├── services/
    │   ├── results/                        # result_engine.py, result_pdf.py, result_notifications.py
    │   ├── identity/profile_service.py     # Profile validation, Pillow photo processing & JSON export
    │   ├── security/rate_limit_service.py  # Persistent IP/account rate limiting & admin unlock
    │   ├── system/analytics_service.py     # Unified dashboard & reports analytics reconciliation
    │   ├── messaging/                      # channels.py (MailSetu/WhatsApp/SMS), otp_service.py
    │   ├── billing/payments.py             # UPI Gateway checkout, webhook verification & receipts
    │   └── documents/                      # pdf_service.py (ReportLab), export_service.py (Excel/CSV)
    ├── routes/
    │   ├── public/                         # auth/, site/, portals/, profile/, results/
    │   ├── admin/                          # overview/, enrollment/, academics/
    │   └── erp/                            # results/, academics/, finance/, campus/, smart/, governance/
    ├── static/css/vidyasetu.css            # Self-contained Forest Emerald & Warm Ivory stylesheet
    └── templates/
        ├── macros/                         # icons.html, logo.html, flash_toasts.html, form_ux.html, analytics_charts.html
        ├── auth/                           # Unified login, registration, OTP elevation
        ├── public/                         # College home, admissions, fee pay, public results/
        ├── portals/                        # Student dashboard, MCQ exam/results, profile, official results/
        ├── admin/                          # Responsive ERP dashboards, Settings, Smart Suite, official results/
        └── superadmin/                     # Multi-campus SaaS tenant management
```

</details>

---

## Quick Start

### Prerequisites
- **Python 3.11+**
- Optional: **Node.js 18+** (only if enabling the live loopback WhatsApp Gateway)

### Run Locally

```bash
git clone https://github.com/vighnya777/vidyasetu.git
cd vidyasetu
pip install -r requirements.txt
cp .env.example .env
python3 run.py
```

Open **`http://127.0.0.1:5000`** in your browser. VidyaSetu auto-bootstraps its SQLite database, RBAC roles, feature switches, and default campus settings on first launch.

---

## Production Deployment

VidyaSetu runs cleanly on **Render + Neon PostgreSQL** (or any VPS/Docker host with Gunicorn):

```bash
export FLASK_ENV=production
export SECRET_KEY="replace-with-strong-random-key"
export DATABASE_URL="postgresql://user:password@host/vidyasetu?sslmode=require"
gunicorn -w 4 -b 0.0.0.0:$PORT wsgi:app
```

> **Performance Tip:** Configure a free uptime ping (every 5–10 minutes) to **`GET /healthz`** to keep the web dyno and Neon PostgreSQL compute warm. Deploy Render and Neon in the same geographic region (e.g., Singapore `ap-southeast-1`) for lowest query latency.

### Environment Variables

| Variable | Purpose |
| :--- | :--- |
| `SECRET_KEY` | Session signing & CSRF token secret |
| `DATABASE_URL` | PostgreSQL connection string in production (SQLite default locally) |
| `MAILSETU_API_URL`, `MAILSETU_API_KEY` | MailSetu REST API endpoint & Bearer key |
| `MAILSETU_SEND_MODE`, `MAILSETU_SMTP_ID`, `MAILSETU_FROM_EMAIL` | MailSetu `platform` or `smtp` delivery configuration |
| `WHATSAPP_GATEWAY_URL`, `WHATSAPP_GATEWAY_API_KEY` | Private loopback WhatsApp Gateway service |
| `UPI_GATEWAY_BASE_URL`, `UPI_GATEWAY_API_KEY`, `UPI_GATEWAY_API_SECRET`, `UPI_GATEWAY_WEBHOOK_SECRET` | Self-hosted UPI Payment Gateway checkout & HMAC verification |
| `UPI_MERCHANT_VPA`, `UPI_MERCHANT_NAME`, `UPI_ORDER_EXPIRY_MINUTES` | Direct UPI fallback & order timeout settings |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL` | Optional direct SMTP fallback |
| `ENABLE_SCHEDULER` | Set to `1` to enable background keep-warm & scheduled tasks |

---

## Contributing

Contributions, bug reports, and feature ideas are welcome! Fork the repository, create a feature branch, test locally with `python3 run.py`, and open a Pull Request with clear descriptions.

---

<div align="center">

<br />

Released under the **[MIT License](LICENSE)** &nbsp;&bull;&nbsp; Built with care for modern Indian campuses.

**&copy; <!-- COPYRIGHT_YEAR_START -->2026<!-- COPYRIGHT_YEAR_END --> VidyaSetu. All Rights Reserved.**<br />
<sub>Copyright year updates automatically every January 1st via GitHub Actions.</sub>

<br />

</div>
