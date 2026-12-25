# VidyaSetu — Open-Source School Management System (School ERP)

**Smart School. Brighter Future.**

VidyaSetu is an open-source, multi-school SaaS School ERP and public school website built with Python Flask, SQLAlchemy, Tailwind CSS, ReportLab PDFs, and **Shraddha Berry WhatsApp** (`berryprotocol`) automation.

## Quick Start

```bash
pip install -r requirements.txt
cp .env.example .env
python3 run.py
```

Open `http://127.0.0.1:5000` in your browser.

## Shraddha Berry WhatsApp Gateway Setup

VidyaSetu runs safely in **Mock Mode** out of the box (logging all WhatsApp/SMS/Email previews in `Admin -> Notices & WhatsApp`). To send real WhatsApp notifications via Shraddha Berry WhatsApp:

```bash
cd whatsapp_gateway
npm install
npm start
```

1. Open `http://127.0.0.1:26031/api/status` or `Admin -> Settings` to scan the WhatsApp QR code.
2. Set `BERRY_WHATSAPP_URL=http://127.0.0.1:26031` and `BERRY_WHATSAPP_API_KEY` in your `.env` file.
3. Restart `python3 run.py`.

## Project Structure

```text
vidyasetu/
├── run.py                  # Development entry point
├── wsgi.py                 # Gunicorn production entry point
├── requirements.txt
├── .env.example
├── LICENSE                 # MIT License
├── whatsapp_gateway/       # Shraddha Berry WhatsApp Node.js service
│   ├── server.js
│   ├── reset-login.js
│   ├── package.json
│   └── patches/
└── app/
    ├── __init__.py         # Flask app factory & scheduler
    ├── core/               # Config, extensions, RBAC decorators
    ├── models/             # Modular SQLAlchemy models (53+ tables)
    ├── services/           # Messaging, Razorpay, PDF, Excel, OTP, Cron
    ├── routes/
    │   ├── public/         # Website, Auth, Parent/Student/Teacher portals
    │   ├── admin/          # Dashboard, Admissions, Students, Academics, Attendance
    │   └── erp/            # Finance, Exams, Communication, Operations, Settings, SuperAdmin
    ├── static/css/
    └── templates/
```

## Demo Accounts (Auto-Created Inbuilt on First Run)

| Role | Login | Password / OTP |
|---|---|---|
| Super Admin | `superadmin@vidyasetu.in` | `admin123` |
| School Admin (Principal) | `principal@vidyasetu.in` | `principal123` |
| Teacher | `teacher@vidyasetu.in` | `teacher123` |
| Accountant | `accountant@vidyasetu.in` | `accountant123` |
| Librarian | `librarian@vidyasetu.in` | `librarian123` |
| Receptionist | `frontdesk@vidyasetu.in` | `frontdesk123` |
| Parent Portal (OTP) | `+919876543210` | Shown on screen in Mock Mode |
| Student Portal | Roll `1042` | `student123` |

## Environment Variables Needed to Go Live

- `SECRET_KEY` — Strong random string for sessions & CSRF
- `DATABASE_URL` — PostgreSQL URL in production (defaults to SQLite)
- `BERRY_WHATSAPP_URL` & `BERRY_WHATSAPP_API_KEY` — Shraddha Berry WhatsApp gateway
- `WHATSAPP_TOKEN` & `WHATSAPP_PHONE_ID` — Optional Meta WhatsApp Cloud API fallback
- `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET` — Live UPI/Card fee collection
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD` — Live email delivery

## License

MIT License — see `LICENSE`.
