#!/usr/bin/env python3
"""Post-deploy health check for VidyaSetu.
Usage:
  PYTHONPATH=. python3 scripts/post_deploy_healthcheck.py --local
  python3 scripts/post_deploy_healthcheck.py https://vidyasetu-1z2y.onrender.com
Exits 0 only if zero 500 errors occur across public, admin, and student routes.
"""
import os
import sys
import tempfile
import urllib.request
import urllib.error


def check_local() -> int:
    os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mktemp(suffix='_hc.db')}")
    os.environ["FLASK_ENV"] = "testing"
    os.environ.setdefault("SECRET_KEY", "vidyasetu-healthcheck")

    from app import create_app
    from app.core.runtime.extensions import db
    from app.models import Role, School, Section, Student, User

    app = create_app()
    app.config["WTF_CSRF_ENABLED"] = False
    app.config["TESTING"] = True

    with app.app_context():
        sid = School.query.first().id
        adm = User.query.filter_by(school_id=sid).join(Role).filter(Role.slug.in_(["super_admin", "school_admin"])).first()
        sec = Section.query.filter_by(school_id=sid, is_archived=False).first()
        stu_role = Role.query.filter_by(slug="student").first()
        stu_user = User.query.filter_by(school_id=sid, role_id=stu_role.id).first() if stu_role else None
        if not stu_user and stu_role and sec:
            stu_user = User(school_id=sid, role_id=stu_role.id, full_name="HC Student", email="hc.stu@college.edu", is_active=True)
            stu_user.set_password("Test@123")
            db.session.add(stu_user)
            db.session.flush()
            db.session.add(Student(school_id=sid, user_id=stu_user.id, admission_no="ADM-HC-1", roll_number="901", first_name="HC", last_name="Student", class_id=sec.class_id, section_id=sec.id, status="Active"))
            db.session.commit()
        adm_id = adm.id
        stu_id = stu_user.id if stu_user else None

    failures = []

    def _hit(client, label, path):
        r = client.get(path, follow_redirects=True)
        status = r.status_code
        ok = status < 500
        print(f"  [{'PASS' if ok else 'FAIL'}] {label:28s} {path:34s} -> HTTP {status}")
        if not ok:
            failures.append((label, path, status))

    pub_c = app.test_client()
    _hit(pub_c, "Public Home", "/")
    _hit(pub_c, "Auth Login", "/auth/login")

    adm_c = app.test_client()
    with adm_c.session_transaction() as sess:
        sess["_user_id"] = str(adm_id)
        sess["_fresh"] = True
        sess["privileged_verified"] = True

    for lbl, path in [
        ("Admin Dashboard", "/admin/"),
        ("Student Attendance", "/admin/attendance/"),
        ("Teacher Attendance", "/admin/attendance/teachers"),
        ("Class Management", "/admin/academics/classes"),
        ("Camera QR Scanner", "/admin/smart/qr-attendance"),
        ("MCQ Quizzes", "/admin/smart/quizzes"),
        ("Official Results", "/admin/results/"),
        ("Admin Settings", "/admin/settings/"),
    ]:
        _hit(adm_c, lbl, path)

    if stu_id:
        stu_c = app.test_client()
        with stu_c.session_transaction() as sess:
            sess["_user_id"] = str(stu_id)
            sess["_fresh"] = True
        _hit(stu_c, "Student Dashboard", "/student/")

    if failures:
        print(f"\nHEALTH CHECK FAILED: {len(failures)} route(s) returned 5xx: {failures}")
        return 1
    print("\nALL HEALTH CHECKS PASSED (zero 500 errors).")
    return 0


def check_remote(base_url: str) -> int:
    base = base_url.rstrip("/")
    failures = []
    for path in ["/", "/auth/login", "/admin/", "/student/"]:
        url = base + path
        req = urllib.request.Request(url, headers={"User-Agent": "VidyaSetu-HealthCheck/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                code = resp.status
        except urllib.error.HTTPError as e:
            code = e.code
        except Exception as exc:
            print(f"  [FAIL] {url} -> {exc}")
            failures.append((path, str(exc)))
            continue
        ok = code < 500
        print(f"  [{'PASS' if ok else 'FAIL'}] {url:55s} -> HTTP {code}")
        if not ok:
            failures.append((path, code))
    if failures:
        print(f"\nREMOTE HEALTH CHECK FAILED: {failures}")
        return 1
    print("\nREMOTE HEALTH CHECK PASSED (zero 500 errors).")
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1].startswith("http"):
        sys.exit(check_remote(sys.argv[1]))
    sys.exit(check_local())
