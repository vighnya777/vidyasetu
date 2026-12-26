<div align="center">

# VidyaSetu — Unified School & College ERP

### *Smart School & College. Transparent Digital Governance.*

<p>
  <a href="#quick-start"><img src="https://img.shields.io/badge/Python-3.11%2B-0D3B26?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.11+"></a>
  <a href="#modular-project-structure"><img src="https://img.shields.io/badge/Flask-3.x_Modular_ERP-059669?style=for-the-badge&logo=flask&logoColor=white" alt="Flask"></a>
  <a href="#mailsetu-email-api-integration"><img src="https://img.shields.io/badge/Email-MailSetu_API-0D3B26?style=for-the-badge&logo=maildotru&logoColor=white" alt="MailSetu API"></a>
  <a href="#self-hosted-whatsapp-gateway"><img src="https://img.shields.io/badge/WhatsApp-Self_Hosted_Gateway-059669?style=for-the-badge&logo=whatsapp&logoColor=white" alt="WhatsApp"></a>
  <a href="#master-control-center-rbac--27-feature-switches"><img src="https://img.shields.io/badge/Security-RBAC_%2B_OTP_Elevation-F59E0B?style=for-the-badge&logoColor=black" alt="RBAC + OTP"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-1F2937?style=for-the-badge" alt="MIT License"></a>
</p>

<p>
  An open-source, multi-campus <strong>School &amp; College Management System</strong> built to run <strong>K-12 Schools, Junior Colleges (Science, Commerce, Arts), and Undergraduate Degree Programs (B.Sc. CS, B.Com, BBA)</strong> from one unified, self-hosted portal — with zero seed scripts, offline self-contained CSS, floating flash notifications, <strong>MailSetu</strong> transactional email, and <strong>Self-Hosted WhatsApp Gateway</strong> automation.
</p>

[Quick Start](#quick-start) • [Campus Modules](#complete-module-suite) • [Security & RBAC](#master-control-center-rbac--27-feature-switches) • [MailSetu Email](#mailsetu-email-api-integration) • [WhatsApp Setup](#self-hosted-whatsapp-gateway) • [Architecture](#modular-project-structure) • [Demo Accounts](#auto-provisioned-demo-accounts)

</div>

---

## Why VidyaSetu?

| Pillar | What VidyaSetu Delivers Out of the Box |
| :--- | :--- |
| **Unified School + College** | Manage Foundational (Nursery–5), Secondary (6–10), Junior College (11–12), and UG Degree programs inside one multi-tenant database. |
| **Zero-Seed Auto-Bootstrap** | Run `python3 run.py` once — tables, default school profile, RBAC matrix, feature toggles, and demo accounts initialize automatically. |
| **Login-Gated Admissions** | Visitors create a verified student account first (`/auth/register`) and sign in (`/auth/login`) before unlocking the Online Admission Form (`/admissions/apply`). |
| **Staff OTP Privilege Shield** | Staff sign in via unified login, then click their role panel button in the top bar and verify a 6-digit OTP (`/auth/elevate`) to unlock admin dashboards. |
| **MailSetu + WhatsApp Gateway** | Automated 10 AM absence alerts, fee reminders, admission confirmations, birthday wishes, and OTPs via MailSetu REST API and private loopback WhatsApp. |
| **Unified Flash Notifications** | Clean, floating top-right Flash Toast notifications across every public, auth, portal, and admin page — zero scattered inline printed banners. |
| **100% Self-Contained UI** | Offline Forest Emerald (`#0D3B26`) & Warm Ivory (`#F7F6F2`) stylesheet (`vidyasetu.css`) + 29 Lucide-style inline SVG icons (`macros/icons.html`) with zero CDN lock-in. |

---

## Authentication, Admission & Security Flow

```mermaid
flowchart LR
    V["Visitor on Flagship Home (/)"] -->|"Clicks Apply Now"| G{"Signed In?"}
    G -->|"No (302 + Flash Toast)"| L["Unified Split Login (/auth/login?next=/admissions/apply)"]
    L -->|"New Student"| R["4-Field Register (/auth/register)\nLive Username & Email Check"]
    R --> L
    L -->|"Student / Parent"| S["Student Portal (/student)\n& Online Admission Form (/admissions/apply)"]
    G -->|"Yes"| S
    L -->|"Staff Role (Admin/Teacher/etc.)"| H["Topbar Role Panel Button"]
    H -->|"6-Digit OTP via MailSetu/WhatsApp"| E["Privilege Elevation (/auth/elevate)"]
    E -->|"Verified Session"| A["RBAC-Enforced Admin ERP (/admin/*)"]
```

### Hardened Security Architecture
- **Hidden Privileged Routes**: `/admin/*`, `/superadmin/*`, and `/teacher/*` return `404` for unauthenticated users, students, and parents — never leaking internal route structure.
- **Private Gateway Isolation**: Requests to `*.js`, `/whatsapp_gateway/*`, and `/api/*` are blocked at the Flask `@app.before_request` boundary (`404`), while the WhatsApp Gateway service binds strictly to `127.0.0.1`.
- **Defense in Depth**: CSRF protection on all forms, login rate limiting (10 attempts / 15 min), Content-Security-Policy (CSP) headers, IDOR tenant checks (`school_id`), and full audit logging (`AuditLog`).

---

## Complete Module Suite

### 1. Public Flagship Campus & Self-Service Portals
- **Flagship School & College Home (`/`)**: Hero + Quick Enquiry, Institutional Metrics Strip, About & Vision/Promise, 4 Academic Wings (Primary to UG), 4-Step Admission Journey, Digital Campus ERP Overview, Campus Facilities, Live Notices/Events/Achievers, and Founders' Desk.
- **Login-Gated Online Admission (`/admissions/apply`)** & **Application Status Tracker (`/admissions/status`)**
- **Public Results (`/results`)** with OTP verification and downloadable PDF Report Cards
- **Online Fee Payment (`/pay-fees`)** with self-hosted UPI Payment Gateway integration and instant PDF Receipts
- **Dedicated Role Portals**: Student Portal (`/student`), Parent OTP Portal (`/parent`), and Teacher Portal (`/teacher`)

### 2. Core School & College ERP (`/admin/*`)
| Module | Capabilities |
| :--- | :--- |
| **Executive Dashboard** | Live admissions, daily attendance %, fee collection vs. dues, birthday alerts, and automation counters |
| **Admissions & Enquiries** | Website enquiry intake, document verification, one-click approval into enrolled `Student` + portal user |
| **Student Directory & Profiles** | Class/section rosters, roll numbers, parent links, ID cards, Excel export, and full student profiles |
| **Academics & Timetables** | Classes, sections, subjects, teacher assignments, period-wise timetables, and PDF exports |
| **Daily Attendance** | Student & staff attendance marking, leave requests, Excel/PDF reports, and 10 AM WhatsApp absence alerts |
| **Exams & Report Cards** | Exam schedules, mark entry, auto-grading, admit card PDFs, and official printable report card PDFs |
| **Fees & Finance** | Fee structures, installment invoices, online/offline receipts, automatic UPI Gateway webhooks, and staff payslips |
| **Campus Operations** | Library catalogue & circulation, Transport routes, Hostel rooms, HR & payroll, Inventory, Front Desk gate passes, Events/Houses, Health & Discipline |
| **Communication Center** | Broadcast notices, reusable message templates, birthday wishes, and full WhatsApp/MailSetu/SMS logs |

### 3. Smart Suite (8 Modern Campus Modules — `/admin/smart/*`)
1. **QR / RFID Attendance** — Instant scan-based classroom & campus gate check-ins
2. **PTM Online Slot Booking** — Conflict-free parent-teacher meeting scheduling
3. **Online MCQ Exams & Auto-Grading** — Timed quizzes in the Student Portal with instant scorecards
4. **LMS Study Materials & Homework** — Digital notes, assignment uploads, and teacher grading remarks
5. **At-Risk Progress Analytics** — Early identification of students with low attendance or declining scores
6. **Online TC & Bonafide Certificates** — One-click official Transfer & Bonafide PDF generation
7. **Bus Pickup & Drop Alerts** — Real-time boarding notifications to parents via WhatsApp
8. **Activity, Uniform & Canteen Fees** — Separate ledger and PDF receipts for extracurricular charges

---

## Master Control Center (RBAC & 27 Feature Switches)

Inside **Admin → Settings (`/admin/settings/`)**, the School Admin controls the entire institution without touching code:

- **27 Master ON/OFF Feature Switches** across 3 groups:
  - *Core & Campus Modules* (Admissions, Fees, Exams, Attendance, Library, Transport, Hostel, Payroll, HR, Front Desk, etc.)
  - *Smart Suite Modules* (QR Attendance, PTM, MCQ Quizzes, LMS, At-Risk Analytics, Certificates, Bus Alerts, Activities)
  - *Automations & Public Portals* (Master WhatsApp, Daily Absence Alerts, Fee Due Reminders, Birthday Wishes, Public Results, Public Fee Pay)
- **Settings-Controlled RBAC Matrix (`5 Roles × 15 Modules`)**:
  - Roles: `Admin`, `Teacher`, `Accountant`, `Librarian`, `Receptionist`
  - Every checkbox immediately updates both sidebar visibility and server-side route enforcement (`403 Forbidden`), while `Admin → Settings` stays locked ON to prevent accidental admin lockout.

---

## Quick Start

### Prerequisites
- Python **3.11+**
- Optional: Node.js **18+** (only if enabling live Self-Hosted WhatsApp Gateway gateway)

### Run Locally in 3 Commands
```bash
pip install -r requirements.txt
cp .env.example .env
python3 run.py
```

Open **`http://127.0.0.1:5000`** in your browser. VidyaSetu auto-bootstraps its SQLite database and demo data on startup.

---

## MailSetu Email API Integration

VidyaSetu uses **MailSetu** (`POST {MAILSETU_API_URL}/v1/emails/send`) as its primary transactional email service for OTP delivery, admission updates, fee notifications, and Settings test emails.

- **Platform Mode (`MAILSETU_SEND_MODE=platform`)**: Sends directly through MailSetu's managed platform without needing an SMTP ID.
- **Custom SMTP Mode (`MAILSETU_SEND_MODE=smtp`)**: Routes through your configured MailSetu `smtp_id` and custom `from` address.
- **Automatic Fallbacks**: Falls back to direct SMTP if configured, or logs clean `MOCK-MAILSETU` previews in `MessageLog` when no API key is set.

```env
MAILSETU_API_URL=https://equivalent-alisa-spideyofficial777-c749c4c7.apps.mistral.run
MAILSETU_API_KEY=ms_live_YOUR_API_KEY
MAILSETU_SEND_MODE=platform
MAILSETU_SMTP_ID=
MAILSETU_FROM_EMAIL=noreply@vidyasetu.in
```

Verify live delivery anytime from **Admin → Settings → Send Test Email (MailSetu)**.

---

## Self-Hosted WhatsApp Gateway Gateway

VidyaSetu runs safely in **Mock Mode** out of the box. To activate real WhatsApp messaging via **Self-Hosted WhatsApp Gateway** on private loopback:

```bash
cd whatsapp_gateway
npm install
npm start
```

1. Open **Admin → Settings** (or `http://127.0.0.1:26031/api/status`) and scan the QR code with your school's WhatsApp account.
2. Add `WHATSAPP_GATEWAY_URL=http://127.0.0.1:26031` and `WHATSAPP_GATEWAY_API_KEY=<secret>` to `.env`.
3. Restart `python3 run.py`.

---

## Modular Project Structure

```text
vidyasetu/
├── run.py                                # Development entrypoint
├── wsgi.py                               # Gunicorn production entrypoint
├── requirements.txt                      # Python dependencies
├── .env.example                          # Environment variable template
├── .gitignore                            # Excludes .env, *.db, __pycache__, node_modules
├── LICENSE                               # MIT License
├── whatsapp_gateway/                     # Private loopback WhatsApp Gateway Node service
│   ├── server.js
│   ├── reset-login.js
│   ├── package.json
│   └── patches/
└── app/
    ├── __init__.py                       # Flask app factory, CSP/security guards & scheduler
    ├── core/
    │   ├── config/settings.py            # App, MailSetu, WhatsApp Gateway, UPI Gateway & SMTP config
    │   ├── security/                     # decorators.py (RBAC/OTP/Feature), rbac.py (5×15 matrix)
    │   └── runtime/                      # extensions.py, toggles.py (27 switches), bootstrap.py
    ├── models/
    │   ├── identity/core.py              # School, Role, User, AuditLog, OtpCode, Setting
    │   ├── academic/                     # admissions.py, academics.py, attendance.py, exams.py
    │   ├── campus/                       # finance.py, operations.py, communication.py
    │   └── smart/smart_suite.py          # QR, PTM, Quizzes, LMS, Certificates, Bus, Activities
    ├── services/
    │   ├── messaging/                    # channels.py (MailSetu/WhatsApp/SMS), otp_service.py
    │   ├── documents/                    # pdf_service.py (ReportLab), export_service.py (Excel)
    │   ├── billing/                      # payments.py (UPI Gateway checkout, auto-detection webhooks & receipts)
    │   └── system/                       # audit_service.py, scheduler_jobs.py (APScheduler)
    ├── routes/
    │   ├── public/                       # auth/views.py, site/views.py, portals/views.py
    │   ├── admin/                        # overview/, enrollment/, academics/
    │   └── erp/                          # academics/, finance/, campus/, smart/, governance/
    ├── static/css/vidyasetu.css          # Offline Forest Emerald & Warm Ivory CSS
    └── templates/
        ├── macros/                       # icons.html (29 SVGs), logo.html, flash_toasts.html
        ├── auth/                         # Split-screen login, 4-field register, OTP elevation
        ├── public/                       # Flagship home, admission portal, results, fee pay
        ├── portals/                      # Student, Parent & Teacher dashboards
        ├── admin/                        # ERP dashboards, Settings Control Center & Smart Suite
        └── superadmin/                   # Multi-school SaaS tenant management
```

---

## Auto-Provisioned Demo Accounts

| Role | Username / Login ID | Email | Password / OTP |
| :--- | :--- | :--- | :--- |
| **Super Admin** | `superadmin` | `superadmin@vidyasetu.in` | `admin123` |
| **School Admin (Principal)** | `principal` | `principal@vidyasetu.in` | `principal123` |
| **Teacher** | `teacher` | `teacher@vidyasetu.in` | `teacher123` |
| **Accountant** | `accountant` | `accountant@vidyasetu.in` | `accountant123` |
| **Librarian** | `librarian` | `librarian@vidyasetu.in` | `librarian123` |
| **Receptionist** | `frontdesk` | `frontdesk@vidyasetu.in` | `frontdesk123` |
| **Parent Portal (OTP)** | `+919876543210` | — | Delivered via Flash Toast in Mock Mode |
| **Student Portal** | Roll `1042` | — | `student123` |

---

## Production Deployment

```bash
# Example Gunicorn launch with PostgreSQL
export FLASK_ENV=production
export SECRET_KEY="replace-with-strong-random-key"
export DATABASE_URL="postgresql://user:password@localhost:5432/vidyasetu"
gunicorn -w 4 -b 0.0.0.0:8000 wsgi:app
```

### Environment Reference
| Variable | Purpose |
| :--- | :--- |
| `SECRET_KEY` | Session signing & CSRF token secret |
| `DATABASE_URL` | PostgreSQL URI in production (SQLite default locally) |
| `MAILSETU_API_URL`, `MAILSETU_API_KEY` | MailSetu REST API endpoint & Bearer key |
| `MAILSETU_SEND_MODE`, `MAILSETU_SMTP_ID`, `MAILSETU_FROM_EMAIL` | MailSetu `platform` or `smtp` delivery settings |
| `WHATSAPP_GATEWAY_URL`, `WHATSAPP_GATEWAY_API_KEY` | Private loopback Self-Hosted WhatsApp Gateway gateway |
| `UPI_GATEWAY_BASE_URL`, `UPI_GATEWAY_API_KEY`, `UPI_GATEWAY_WEBHOOK_SECRET`, `UPI_MERCHANT_VPA` | Self-hosted UPI Payment Gateway & Direct UPI fee collection |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` | Optional direct SMTP fallback |

---

## License

Released under the **MIT License** — see [`LICENSE`](LICENSE) for details.
