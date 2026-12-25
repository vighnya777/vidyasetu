from functools import wraps
from flask import abort, flash, g, redirect, request, url_for
from flask_login import current_user, login_required
from app.core.security.rbac import module_for_endpoint, user_can


ADMIN_ROLES = {
    "super_admin",
    "school_admin",
    "vice_principal",
    "teacher",
    "accountant",
    "librarian",
    "transport_manager",
    "receptionist",
}


def admin_access_required(f):
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        if current_user.role_slug not in ADMIN_ROLES:
            flash("Access denied. Parents and students cannot access the Admin Panel.", "danger")
            if current_user.role_slug == "parent":
                return redirect(url_for("portals.parent_dashboard"))
            if current_user.role_slug == "student":
                return redirect(url_for("portals.student_dashboard"))
            abort(403)
        return f(*args, **kwargs)
    return decorated


def roles_required(*allowed_roles):
    def wrapper(f):
        @wraps(f)
        @login_required
        def decorated(*args, **kwargs):
            if current_user.role_slug == "super_admin":
                return f(*args, **kwargs)
            mod = module_for_endpoint(request.endpoint)
            if mod:
                if not user_can(current_user, mod, current_school_id()):
                    flash("You do not have permission to access this module.", "danger")
                    abort(403)
                return f(*args, **kwargs)
            if current_user.role_slug not in allowed_roles:
                flash("You do not have permission to access this module.", "danger")
                abort(403)
            return f(*args, **kwargs)
        return decorated
    return wrapper


def feature_required(feature_attr):
    def wrapper(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            school = getattr(g, "school", None)
            if school and not getattr(school, feature_attr, True):
                flash("This module is not enabled on your school's current plan.", "warning")
                return redirect(url_for("dashboard.index"))
            return f(*args, **kwargs)
        return decorated
    return wrapper


def current_school_id():
    if current_user.is_authenticated and current_user.school_id:
        return current_user.school_id
    if getattr(g, "school", None):
        return g.school.id
    return 1
