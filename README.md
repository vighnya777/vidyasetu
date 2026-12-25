# VidyaSetu — Open-Source School & College Management System (ERP)

**Smart School & College. Unified Digital Governance.**

VidyaSetu is an open-source (MIT), multi-campus **School & College ERP** and public institutional portal built with Python Flask, SQLAlchemy, offline self-contained CSS, ReportLab PDFs, **MailSetu** transactional email API, and **Shraddha Berry WhatsApp** (`berryprotocol@0.1.10`) automation.

Designed to manage an entire **K-12 School, Junior College (Science, Commerce, Arts), and Undergraduate College (B.Sc. CS, B.Com, BBA)** end-to-end from a single browser-based portal — with zero seed scripts and automatic first-run bootstrapping.

---

## Key Capabilities

### Public Flagship Campus & Login-Gated Admissions
- **Flagship School & College Home Page**: Institutional metrics, Vision & Promise, 4 Academic Wings (Foundational & Primary, Middle & Secondary, Junior College, UG College), 4-step admission journey, Digital Campus ERP overview, Campus Facilities, live Notices/Events/Achievers board, and Quick Admission Enquiry.
- **Login-Gated Online Admission Portal (`/admissions/apply`)**: Unauthenticated visitors are automatically redirected to `/auth/login?next=/admissions/apply` so every admission submission is tied to a verified student account. Newly registered students see a dedicated onboarding card on `/student` to open the Admission Form or track application status.
- **Public Self-Service**: Online Results (`/results`), Online Fee Payment (`/pay-fees`), Admission Status Tracker (`/admissions/status`), Notices, Events, Faculty, Alumni, and Careers.

### Unified Authentication, Live Validation & Security
- **Split-Screen Auth UI**: Forest Emerald & Warm Ivory split-screen Login (`/auth/login`) and 4-field Registration (`/auth/register` — Username, Email, Password, Confirm Password).
- **Real-Time Inline Registration Checks**: Live availability validation via `/auth/check-availability` immediately notifies users below the field if a username or email is already taken.
- **Staff 6-Digit OTP Privilege Elevation (`/auth/elevate`)**: Staff roles sign in through the same unified login, then click their role button in the top bar and verify a 6-digit security OTP before accessing privileged dashboards.
- **Hidden Admin Routes & Hardening**: `/admin`, `/superadmin`, and `/teacher` return `404` for public/student/parent users; internal `.js`, `/whatsapp_gateway`, and `/api/` paths are blocked from public access (`404`), paired with CSP/security headers, CSRF protection, and login rate limiting.

### Master Control Center (Settings, RBAC & Feature Switches)
- **Settings-Controlled RBAC Matrix**: Fine-grained `5 Staff Roles × 15 Modules` permission matrix (`Admin`, `Teacher`, `Accountant`, `Librarian`, `Receptionist`) enforced both in sidebar navigation and server-side (`403`).
- **27 Master ON/OFF Switches**: Toggle any Core module, Smart Suite feature, public portal, or WhatsApp/Email automation on or off in one click.
- **Live Integration Controls**: Monitor **MailSetu Email API** and **Shraddha Berry WhatsApp** status and trigger one-click test emails/messages directly from Settings.

### Smart Suite (8 Modern Campus Modules)
1. **QR / RFID Attendance** with automated 10 AM parent absence alerts
2. **PTM Online Slot Booking** for parents and class teachers
3. **Online MCQ Exams & Auto-Grading** in the Student Portal
4. **LMS Study Materials & Homework Submissions**
5. **At-Risk Student Progress Analytics**
6. **Online TC & Bonafide Certificate PDF Requests**
7. **Bus Pickup & Drop WhatsApp Alerts**
8. **Activity, Uniform, Canteen & Picnic Fee Management**

### Crisp Inline SVG Icon System
- 29 Lucide-style inline SVG icons (`app/templates/macros/icons.html`) across navigation, dashboards, feature cards, and auth views — zero external CDN dependencies and clean visual hierarchy.

---

## Quick Start

```bash
pip install -r requirements.txt
cp .env.example .env
python3 run.py
```

Open `http://127.0.0.1:5000` in your browser. On first launch, VidyaSetu automatically creates all database tables and provisions demo accounts — no separate seed script required.

---

## MailSetu Email API Integration

VidyaSetu uses **MailSetu** (`POST {MAILSETU_API_URL}/v1/emails/send`) as its primary transactional email engine for OTP codes, admission notifications, fee reminders, and test emails, with automatic direct-SMTP fallback and safe `MOCK-MAILSETU` preview logging when no API key is set.

Add to your `.env`:

```env
MAILSETU_API_URL=https://equivalent-alisa-spideyofficial777-c749c4c7.apps.mistral.run
MAILSETU_API_KEY=ms_live_YOUR_API_KEY
MAILSETU_SEND_MODE=platform   # "platform" or "smtp"
MAILSETU_SMTP_ID=             # Required only when MAILSETU_SEND_MODE=smtp
MAILSETU_FROM_EMAIL=noreply@vidyasetu.in
```

Test delivery anytime from **Admin → Settings → Send Test Email (MailSetu)**.

---

## Shraddha Berry WhatsApp Gateway Setup

VidyaSetu runs safely in **Mock Mode** out of the box (logging previews in **Admin → Notices & WhatsApp**). To send live WhatsApp messages via Shraddha Berry WhatsApp on private loopback (`127.0.0.1`):

```bash
cd whatsapp_gateway
npm install
npm start
```

1. Open `Admin -> Settings` (or `http://127.0.0.1:26031/api/status`) and scan the WhatsApp QR code.
2. Set `BERRY_WHATSAPP_URL=http://127.0.0.1:26031` and `BERRY_WHATSAPP_API_KEY` in `.env`.
3. Restart `python3 run.py`.

---

## Modular Project Structure

```text
vidyasetu/
├── run.py                          # Development entrypoint
├── wsgi.py                         # Production Gunicorn entrypoint
├── requirements.txt
├── .env.example
├── .gitignore
├── LICENSE                         # MIT License
├── whatsapp_gateway/               # Private loopback Berry WhatsApp service
│   ├── server.js
│   ├── reset-login.js
│   ├── package.json
│   └── patches/
└── app/
    ├── __init__.py                 # Flask app factory, security guards & scheduler
    ├── core/
    │   ├── config/settings.py      # Environment & integration config
    │   ├── security/               # decorators.py, rbac.py
    │   └── runtime/                # extensions.py, toggles.py, bootstrap.py
    ├── models/
    │   ├── identity/core.py        # School, Role, User, AuditLog, OtpCode, Setting
    │   ├── academic/               # admissions.py, academics.py, attendance.py, exams.py
    │   ├── campus/                 # finance.py, operations.py, communication.py
    │   └── smart/smart_suite.py    # QR, PTM, Quizzes, LMS, Certificates, Bus, Activities
    ├── services/
    │   ├── messaging/              # channels.py (MailSetu/WhatsApp/SMS), otp_service.py
    │   ├── documents/              # pdf_service.py, export_service.py
    │   ├── billing/                # payments.py (Razorpay & receipts)
    │   └── system/                 # audit_service.py, scheduler_jobs.py
    ├── routes/
    │   ├── public/                 # auth/, site/, portals/
    │   ├── admin/                  # overview/, enrollment/, academics/
    │   └── erp/                    # academics/, finance/, campus/, smart/, governance/
    ├── static/css/vidyasetu.css    # Offline self-contained VidyaSetu design system
    └── templates/                  # macros/icons.html, auth/, public/, portals/, admin/, superadmin/
```

---

## Auto-Provisioned Demo Accounts

| Role | Username / Identifier | Email | Password / OTP |
|---|---|---|---|
| Super Admin | `superadmin` | `superadmin@vidyasetu.in` | `admin123` |
| School Admin (Principal) | `principal` | `principal@vidyasetu.in` | `principal123` |
| Teacher | `teacher` | `teacher@vidyasetu.in` | `teacher123` |
| Accountant | `accountant` | `accountant@vidyasetu.in` | `accountant123` |
| Librarian | `librarian` | `librarian@vidyasetu.in` | `librarian123` |
| Receptionist | `frontdesk` | `frontdesk@vidyasetu.in` | `frontdesk123` |
| Parent Portal (OTP) | `+919876543210` | — | Shown on screen in Mock Mode |
| Student Portal | Roll `1042` | — | `student123` |

---

## Production Environment Variables

- `SECRET_KEY` — Strong random string for sessions and CSRF protection
- `DATABASE_URL` — PostgreSQL connection string in production (defaults to SQLite locally)
- `MAILSETU_API_URL`, `MAILSETU_API_KEY`, `MAILSETU_SEND_MODE`, `MAILSETU_SMTP_ID`, `MAILSETU_FROM_EMAIL` — MailSetu transactional email API
- `BERRY_WHATSAPP_URL`, `BERRY_WHATSAPP_API_KEY` — Private Shraddha Berry WhatsApp gateway
- `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_ID` — Optional Meta WhatsApp Cloud API fallback
- `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` — Live UPI/Card online fee collection
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` — Optional direct SMTP fallback

---

## License

MIT License — see [`LICENSE`](LICENSE).
