from datetime import date, timedelta
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from app.core.security.decorators import roles_required
from app.core.runtime.extensions import db
from app.models import Role, School, SchoolClass, Section, User
from app.services.system.audit_service import log_audit

superadmin_bp = Blueprint("superadmin", __name__, url_prefix="/superadmin")


@superadmin_bp.route("/", methods=["GET", "POST"])
@roles_required("super_admin")
def index():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "create_school":
            name = request.form.get("name", "").strip()
            slug = request.form.get("slug", "").strip().lower().replace(" ", "-")
            if name and slug and not School.query.filter_by(slug=slug).first():
                sc = School(
                    name=name,
                    slug=slug,
                    phone=request.form.get("phone", "").strip(),
                    email=request.form.get("email", "").strip(),
                    plan_name=request.form.get("plan_name", "Standard"),
                    plan_expiry=date.today() + timedelta(days=365),
                    enable_hostel=bool(request.form.get("enable_hostel")),
                    enable_transport=bool(request.form.get("enable_transport")),
                    enable_library=bool(request.form.get("enable_library")),
                )
                db.session.add(sc)
                db.session.flush()
                cls = SchoolClass(school_id=sc.id, name="Class 1", numeric_order=1)
                db.session.add(cls)
                db.session.flush()
                db.session.add(Section(school_id=sc.id, class_id=cls.id, name="A", room_no="101"))
                admin_role = Role.query.filter_by(slug="school_admin").first()
                if admin_role:
                    u = User(
                        school_id=sc.id,
                        role_id=admin_role.id,
                        full_name=f"{name} Admin",
                        email=f"admin@{slug}.in",
                        phone=sc.phone,
                    )
                    u.set_password("admin123")
                    db.session.add(u)
                db.session.commit()
                log_audit("CREATE", "School", sc.id, f"Created tenant school {sc.name}")
                flash(f"School '{sc.name}' created with admin login admin@{slug}.in / admin123.", "success")
        elif action == "toggle_features":
            sc = db.session.get(School, request.form.get("school_id", type=int))
            if sc:
                sc.enable_hostel = bool(request.form.get("enable_hostel"))
                sc.enable_transport = bool(request.form.get("enable_transport"))
                sc.enable_library = bool(request.form.get("enable_library"))
                sc.plan_name = request.form.get("plan_name", sc.plan_name)
                db.session.commit()
                flash(f"Updated plan & feature toggles for {sc.name}.", "success")
        elif action == "switch_school":
            sc_id = request.form.get("school_id", type=int)
            if db.session.get(School, sc_id):
                session["active_school_id"] = sc_id
                flash("Switched active school context.", "info")
        return redirect(url_for("superadmin.index"))

    schools = School.query.order_by(School.id.asc()).all()
    return render_template("superadmin/dashboard.html", schools=schools)
