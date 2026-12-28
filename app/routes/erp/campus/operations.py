from app.services.system.audit_service import log_audit
from datetime import date, datetime, timedelta
from flask import Blueprint, flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from app.core.runtime.extensions import db
from app.models import (
    Asset,
    Book,
    BookIssue,
    CareerApplication,
    DisciplineRecord,
    Event,
    GatePass,
    HostelAllocation,
    HostelRoom,
    House,
    InventoryItem,
    MedicalRecord,
    Route,
    Staff,
    Student,
    TransportAssignment,
    Vehicle,
    Visitor,
)
from app.services.messaging.channels import send_whatsapp
from app.core.security.decorators import current_school_id, feature_required, roles_required

operations_bp = Blueprint("operations", __name__, url_prefix="/admin/ops")


@operations_bp.route("/library", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "librarian")
@feature_required("enable_library")
def library():
    sid = current_school_id()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add_book":
            copies = request.form.get("total_copies", 1, type=int)
            db.session.add(Book(
                school_id=sid,
                title=request.form.get("title", "").strip(),
                author=request.form.get("author", "").strip(),
                isbn=request.form.get("isbn", "").strip(),
                rack_no=request.form.get("rack_no", "A1").strip(),
                total_copies=copies,
                available_copies=copies,
            ))
            db.session.commit()
            flash("Book added to library catalogue.", "success")
        elif action == "issue_book":
            book = Book.query.filter_by(id=request.form.get("book_id", type=int), school_id=sid).first()
            if book and book.available_copies > 0:
                book.available_copies -= 1
                db.session.add(BookIssue(
                    school_id=sid,
                    book_id=book.id,
                    student_id=request.form.get("student_id", type=int),
                    issue_date=date.today(),
                    due_date=date.today() + timedelta(days=14),
                    status="Issued",
                ))
                db.session.commit()
                flash(f"Issued '{book.title}'.", "success")
            else:
                flash("No available copies.", "danger")
        elif action == "return_book":
            from app.core.runtime.toggles import get_library_fine_rate
            issue = BookIssue.query.filter_by(id=request.form.get("issue_id", type=int), school_id=sid).first()
            if issue and issue.status == "Issued":
                ret_str = request.form.get("return_date", "").strip()
                ret_dt = datetime.strptime(ret_str, "%Y-%m-%d").date() if ret_str else date.today()
                fine_rate = get_library_fine_rate(sid)
                overdue_days = max(0, (ret_dt - issue.due_date).days) if issue.due_date else 0
                issue.status = "Returned"
                issue.return_date = ret_dt
                issue.fine_amount = round(overdue_days * fine_rate, 2)
                issue.book.available_copies = min(issue.book.total_copies, (issue.book.available_copies or 0) + 1)
                db.session.commit()
                flash(f"Book returned on {ret_dt.strftime('%d %b %Y')}. Late fine: ₹{issue.fine_amount:.0f} ({overdue_days} overdue day(s) × ₹{fine_rate:g}/day).", "success")
        return redirect(url_for("operations.library"))

    from app.core.runtime.toggles import get_library_fine_rate
    from app.models import BookReservation
    fine_rate = get_library_fine_rate(sid)
    today = date.today()
    all_issues = BookIssue.query.filter_by(school_id=sid).order_by(BookIssue.created_at.desc()).all()
    overdue_issues = []
    for iss in all_issues:
        if iss.status == "Issued" and iss.due_date and iss.due_date < today:
            od_days = (today - iss.due_date).days
            overdue_issues.append({"issue": iss, "days": od_days, "fine": round(od_days * fine_rate, 2)})
    reservations = BookReservation.query.filter_by(school_id=sid, status="Active").order_by(BookReservation.created_at.desc()).all()
    return render_template(
        "admin/library.html",
        books=Book.query.filter_by(school_id=sid).all(),
        issues=all_issues,
        overdue_issues=overdue_issues,
        reservations=reservations,
        fine_rate=fine_rate,
        today_iso=today.isoformat(),
        students=Student.query.filter_by(school_id=sid, status="Active").all(),
    )


@operations_bp.route("/transport", methods=["GET", "POST"])
@roles_required("school_admin", "transport_manager")
@feature_required("enable_transport")
def transport():
    sid = current_school_id()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add_vehicle":
            db.session.add(Vehicle(
                school_id=sid,
                registration_no=request.form.get("registration_no", "").strip().upper(),
                capacity=request.form.get("capacity", 40, type=int),
                driver_name=request.form.get("driver_name", "").strip(),
                driver_phone=request.form.get("driver_phone", "").strip(),
            ))
            db.session.commit()
            flash("Vehicle added.", "success")
        elif action == "add_route":
            db.session.add(Route(
                school_id=sid,
                name=request.form.get("name", "").strip(),
                stops=request.form.get("stops", "").strip(),
                monthly_fee=request.form.get("monthly_fee", 1200.0, type=float),
                vehicle_id=request.form.get("vehicle_id", type=int),
            ))
            db.session.commit()
            flash("Transport route created.", "success")
        elif action == "edit_vehicle":
            v = Vehicle.query.filter_by(id=request.form.get("vehicle_id", type=int), school_id=sid).first()
            if v:
                v.registration_no = request.form.get("registration_no", v.registration_no).strip().upper()
                v.capacity = request.form.get("capacity", v.capacity, type=int) or v.capacity
                v.driver_name = request.form.get("driver_name", v.driver_name).strip()
                v.driver_phone = request.form.get("driver_phone", v.driver_phone).strip()
                db.session.commit()
                log_audit("edit_vehicle", "Vehicle", v.id, f"Updated vehicle {v.registration_no}")
                flash(f"Vehicle {v.registration_no} updated.", "success")
        elif action == "delete_vehicle":
            v = Vehicle.query.filter_by(id=request.form.get("vehicle_id", type=int), school_id=sid).first()
            if v:
                reg = v.registration_no
                Route.query.filter_by(school_id=sid, vehicle_id=v.id).update({"vehicle_id": None})
                db.session.delete(v)
                db.session.commit()
                log_audit("delete_vehicle", "Vehicle", v.id, f"Deleted vehicle {reg}")
                flash(f"Vehicle {reg} deleted.", "info")
        elif action == "edit_route":
            rt = Route.query.filter_by(id=request.form.get("route_id", type=int), school_id=sid).first()
            if rt:
                rt.name = request.form.get("name", rt.name).strip()
                rt.stops = request.form.get("stops", rt.stops).strip()
                rt.monthly_fee = max(0.0, request.form.get("monthly_fee", rt.monthly_fee, type=float) or 0.0)
                rt.vehicle_id = request.form.get("vehicle_id", type=int) or None
                db.session.commit()
                log_audit("edit_route", "Route", rt.id, f"Updated route {rt.name}")
                flash(f"Route '{rt.name}' updated.", "success")
        elif action == "toggle_route":
            rt = Route.query.filter_by(id=request.form.get("route_id", type=int), school_id=sid).first()
            if rt:
                rt.is_active = not bool(getattr(rt, "is_active", True))
                db.session.commit()
                log_audit("toggle_route", "Route", rt.id, f"Route {rt.name} active={rt.is_active}")
                flash(f"Route '{rt.name}' {'restored' if rt.is_active else 'archived'}.", "info")
        elif action == "delete_route":
            rt = Route.query.filter_by(id=request.form.get("route_id", type=int), school_id=sid).first()
            if rt:
                rname = rt.name
                TransportAssignment.query.filter_by(school_id=sid, route_id=rt.id).delete()
                db.session.delete(rt)
                db.session.commit()
                log_audit("delete_route", "Route", rt.id, f"Deleted route {rname}")
                flash(f"Route '{rname}' deleted.", "info")
        elif action == "assign_student":
            db.session.add(TransportAssignment(
                school_id=sid,
                student_id=request.form.get("student_id", type=int),
                route_id=request.form.get("route_id", type=int),
                pickup_stop=request.form.get("pickup_stop", "").strip(),
            ))
            db.session.commit()
            log_audit("assign_transport", "TransportAssignment", sid, "Assigned student to transport route")
            flash("Student assigned to route.", "success")
        return redirect(url_for("operations.transport"))

    return render_template(
        "admin/transport.html",
        vehicles=Vehicle.query.filter_by(school_id=sid).all(),
        routes=Route.query.filter_by(school_id=sid).all(),
        assignments=TransportAssignment.query.filter_by(school_id=sid).all(),
        students=Student.query.filter_by(school_id=sid, status="Active").all(),
    )


@operations_bp.route("/hostel", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal")
@feature_required("enable_hostel")
def hostel():
    sid = current_school_id()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add_room":
            db.session.add(HostelRoom(
                school_id=sid,
                block_name=request.form.get("block_name", "Block A"),
                room_no=request.form.get("room_no", "").strip(),
                capacity=request.form.get("capacity", 4, type=int),
                monthly_fee=request.form.get("monthly_fee", 4500.0, type=float),
                warden_name=request.form.get("warden_name", "").strip(),
            ))
            db.session.commit()
            flash("Hostel room added.", "success")
        elif action == "allocate":
            rm = HostelRoom.query.filter_by(id=request.form.get("room_id", type=int), school_id=sid).first()
            if rm and rm.occupied < rm.capacity:
                rm.occupied += 1
                db.session.add(HostelAllocation(
                    school_id=sid,
                    room_id=rm.id,
                    student_id=request.form.get("student_id", type=int),
                    bed_no=str(rm.occupied),
                ))
                db.session.commit()
                log_audit("allocate_hostel", "HostelRoom", rm.id, f"Allocated bed in {rm.block_name}-{rm.room_no}")
                flash("Hostel bed allocated.", "success")
        elif action == "edit_room":
            rm = HostelRoom.query.filter_by(id=request.form.get("room_id", type=int), school_id=sid).first()
            if rm:
                rm.block_name = request.form.get("block_name", rm.block_name).strip()
                rm.room_no = request.form.get("room_no", rm.room_no).strip()
                rm.capacity = max(1, request.form.get("capacity", rm.capacity, type=int) or rm.capacity)
                rm.monthly_fee = max(0.0, request.form.get("monthly_fee", rm.monthly_fee, type=float) or 0.0)
                rm.warden_name = request.form.get("warden_name", rm.warden_name).strip()
                db.session.commit()
                log_audit("edit_hostel_room", "HostelRoom", rm.id, f"Updated room {rm.block_name}-{rm.room_no}")
                flash(f"Room {rm.block_name} - {rm.room_no} updated.", "success")
        elif action == "delete_room":
            rm = HostelRoom.query.filter_by(id=request.form.get("room_id", type=int), school_id=sid).first()
            if rm:
                label = f"{rm.block_name} - {rm.room_no}"
                HostelAllocation.query.filter_by(school_id=sid, room_id=rm.id).delete()
                db.session.delete(rm)
                db.session.commit()
                log_audit("delete_hostel_room", "HostelRoom", rm.id, f"Deleted room {label}")
                flash(f"Hostel room {label} deleted.", "info")
        elif action == "vacate_bed":
            alloc = HostelAllocation.query.filter_by(id=request.form.get("allocation_id", type=int), school_id=sid).first()
            if alloc:
                if alloc.room and alloc.room.occupied > 0:
                    alloc.room.occupied -= 1
                db.session.delete(alloc)
                db.session.commit()
                log_audit("vacate_hostel_bed", "HostelAllocation", alloc.id, "Vacated hostel bed")
                flash("Hostel bed vacated.", "info")
        return redirect(url_for("operations.hostel"))

    return render_template(
        "admin/hostel.html",
        rooms=HostelRoom.query.filter_by(school_id=sid).all(),
        allocations=HostelAllocation.query.filter_by(school_id=sid).all(),
        students=Student.query.filter_by(school_id=sid, status="Active").all(),
    )


@operations_bp.route("/hr", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal")
def hr():
    sid = current_school_id()
    if request.method == "POST":
        action = request.form.get("action") or "add_staff"
        if action == "edit_staff":
            stf = Staff.query.filter_by(id=request.form.get("staff_id", type=int), school_id=sid).first()
            if stf:
                stf.full_name = request.form.get("full_name", stf.full_name).strip()
                stf.designation = request.form.get("designation", stf.designation).strip()
                stf.department = request.form.get("department", stf.department).strip()
                stf.qualification = request.form.get("qualification", stf.qualification).strip()
                stf.phone = request.form.get("phone", stf.phone).strip()
                stf.email = request.form.get("email", stf.email).strip()
                stf.basic_salary = max(0.0, request.form.get("basic_salary", stf.basic_salary, type=float) or 0.0)
                db.session.commit()
                log_audit("edit_staff", "Staff", stf.id, f"Updated staff {stf.employee_code} ({stf.full_name})")
                flash(f"Staff member {stf.full_name} updated.", "success")
        elif action == "toggle_staff_status":
            stf = Staff.query.filter_by(id=request.form.get("staff_id", type=int), school_id=sid).first()
            if stf:
                stf.status = "Inactive" if (stf.status or "Active") == "Active" else "Active"
                db.session.commit()
                log_audit("toggle_staff_status", "Staff", stf.id, f"Set {stf.employee_code} status={stf.status}")
                flash(f"Staff member {stf.full_name} marked {stf.status}.", "info")
        elif action == "delete_staff":
            stf = Staff.query.filter_by(id=request.form.get("staff_id", type=int), school_id=sid).first()
            if stf:
                nm = f"{stf.employee_code} {stf.full_name}"
                db.session.delete(stf)
                db.session.commit()
                log_audit("delete_staff", "Staff", stf.id, f"Deleted staff {nm}")
                flash(f"Staff member {nm} deleted.", "info")
        else:
            code = f"EMP-{Staff.query.filter_by(school_id=sid).count() + 101}"
            stf = Staff(
                school_id=sid,
                employee_code=code,
                full_name=request.form.get("full_name", "").strip(),
                designation=request.form.get("designation", "Teacher").strip(),
                department=request.form.get("department", "Academics").strip(),
                qualification=request.form.get("qualification", "").strip(),
                phone=request.form.get("phone", "").strip(),
                email=request.form.get("email", "").strip(),
                basic_salary=request.form.get("basic_salary", 30000.0, type=float),
            )
            db.session.add(stf)
            db.session.commit()
            log_audit("add_staff", "Staff", stf.id, f"Added staff {code} ({stf.full_name})")
            flash("Staff member added.", "success")
        return redirect(url_for("operations.hr"))

    return render_template(
        "admin/hr.html",
        staff_list=Staff.query.filter_by(school_id=sid).all(),
        careers=CareerApplication.query.filter_by(school_id=sid).order_by(CareerApplication.created_at.desc()).all(),
    )


@operations_bp.route("/frontdesk", methods=["GET", "POST"])
@roles_required("school_admin", "receptionist")
def frontdesk():
    sid = current_school_id()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add_visitor":
            pno = f"VP-{Visitor.query.filter_by(school_id=sid).count() + 101}"
            db.session.add(Visitor(
                school_id=sid,
                visitor_name=request.form.get("visitor_name", "").strip(),
                phone=request.form.get("phone", "").strip(),
                id_proof=request.form.get("id_proof", "").strip(),
                purpose=request.form.get("purpose", "").strip(),
                whom_to_meet=request.form.get("whom_to_meet", "").strip(),
                entry_time=datetime.utcnow(),
                pass_no=pno,
            ))
            db.session.commit()
            flash(f"Visitor checked in (Pass {pno}).", "success")
        elif action == "exit_visitor":
            v = Visitor.query.filter_by(id=request.form.get("visitor_id", type=int), school_id=sid).first()
            if v:
                v.exit_time = datetime.utcnow()
                db.session.commit()
                flash("Visitor exit recorded.", "info")
        elif action == "gate_pass":
            gp_no = f"GP-{GatePass.query.filter_by(school_id=sid).count() + 101}"
            db.session.add(GatePass(
                school_id=sid,
                pass_no=gp_no,
                student_id=request.form.get("student_id", type=int),
                reason=request.form.get("reason", "Early Leave").strip(),
                pickup_person=request.form.get("pickup_person", "").strip(),
                parent_otp_verified=True,
                issued_by=current_user.id,
            ))
            db.session.commit()
            flash(f"Gate Pass {gp_no} issued.", "success")
        return redirect(url_for("operations.frontdesk"))

    return render_template(
        "admin/frontdesk.html",
        visitors=Visitor.query.filter_by(school_id=sid).order_by(Visitor.entry_time.desc()).limit(25).all(),
        gate_passes=GatePass.query.filter_by(school_id=sid).order_by(GatePass.created_at.desc()).limit(20).all(),
        students=Student.query.filter_by(school_id=sid, status="Active").all(),
    )


@operations_bp.route("/health-discipline", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal", "teacher")
def health_discipline():
    sid = current_school_id()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add_medical":
            db.session.add(MedicalRecord(
                school_id=sid,
                student_id=request.form.get("student_id", type=int),
                record_date=date.today(),
                record_type=request.form.get("record_type", "Checkup"),
                height_cm=request.form.get("height_cm", type=float),
                weight_kg=request.form.get("weight_kg", type=float),
                allergies=request.form.get("allergies", "").strip(),
                notes=request.form.get("notes", "").strip(),
            ))
            db.session.commit()
            flash("Medical record saved.", "success")
        elif action == "add_discipline":
            st = Student.query.filter_by(id=request.form.get("student_id", type=int), school_id=sid).first()
            rtype = request.form.get("remark_type", "Positive")
            rec = DisciplineRecord(
                school_id=sid,
                student_id=st.id,
                incident_date=date.today(),
                remark_type=rtype,
                title=request.form.get("title", "").strip(),
                description=request.form.get("description", "").strip(),
                recorded_by=current_user.id,
            )
            if rtype == "Serious" and st.primary_parent:
                send_whatsapp(
                    sid,
                    st.primary_parent.whatsapp_number,
                    f"Important Notice from {g.school.name}: A discipline incident was recorded for {st.full_name} ({rec.title}). Please contact the class coordinator.",
                    template_code="discipline_alert",
                    recipient_name=st.primary_parent.father_name or "Parent",
                )
                rec.parent_notified = True
            db.session.add(rec)
            db.session.commit()
            flash("Discipline remark recorded.", "success")
        return redirect(url_for("operations.health_discipline"))

    return render_template(
        "admin/health_discipline.html",
        medical=MedicalRecord.query.filter_by(school_id=sid).order_by(MedicalRecord.record_date.desc()).limit(25).all(),
        discipline=DisciplineRecord.query.filter_by(school_id=sid).order_by(DisciplineRecord.incident_date.desc()).limit(25).all(),
        students=Student.query.filter_by(school_id=sid, status="Active").all(),
    )


@operations_bp.route("/events-houses", methods=["GET", "POST"])
@roles_required("school_admin", "vice_principal")
def events_houses():
    sid = current_school_id()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add_event":
            db.session.add(Event(
                school_id=sid,
                title=request.form.get("title", "").strip(),
                category=request.form.get("category", "Cultural"),
                event_date=datetime.strptime(request.form.get("event_date"), "%Y-%m-%d").date(),
                venue=request.form.get("venue", "Main Campus").strip(),
                description=request.form.get("description", "").strip(),
                is_public=True,
            ))
            db.session.commit()
            flash("Event added.", "success")
        elif action == "edit_event":
            ev = Event.query.filter_by(id=request.form.get("event_id", type=int), school_id=sid).first()
            if ev:
                ev.title = request.form.get("title", ev.title).strip()
                ev.category = request.form.get("category", ev.category).strip()
                if request.form.get("event_date"):
                    ev.event_date = datetime.strptime(request.form.get("event_date"), "%Y-%m-%d").date()
                ev.venue = request.form.get("venue", ev.venue).strip()
                ev.description = request.form.get("description", ev.description).strip()
                db.session.commit()
                log_audit("edit_event", "Event", ev.id, f"Updated event {ev.title}")
                flash(f"Event '{ev.title}' updated.", "success")
        elif action == "cancel_event":
            ev = Event.query.filter_by(id=request.form.get("event_id", type=int), school_id=sid).first()
            if ev:
                ev.status = "Scheduled" if (ev.status or "Scheduled") == "Cancelled" else "Cancelled"
                ev.is_public = (ev.status != "Cancelled")
                db.session.commit()
                log_audit("cancel_event", "Event", ev.id, f"Event '{ev.title}' status={ev.status}")
                flash(f"Event '{ev.title}' marked {ev.status}.", "info")
        elif action == "delete_event":
            ev = Event.query.filter_by(id=request.form.get("event_id", type=int), school_id=sid).first()
            if ev:
                t = ev.title
                db.session.delete(ev)
                db.session.commit()
                log_audit("delete_event", "Event", ev.id, f"Deleted event {t}")
                flash(f"Event '{t}' deleted.", "info")
        elif action == "add_points":
            h = House.query.filter_by(id=request.form.get("house_id", type=int), school_id=sid).first()
            if h:
                h.points += request.form.get("points", 10, type=int)
                db.session.commit()
                flash(f"Updated points for {h.name}.", "success")
        return redirect(url_for("operations.events_houses"))

    return render_template(
        "admin/events_houses.html",
        events=Event.query.filter_by(school_id=sid).order_by(Event.event_date.asc()).all(),
        houses=House.query.filter_by(school_id=sid).order_by(House.points.desc()).all(),
    )


@operations_bp.route("/inventory", methods=["GET", "POST"])
@roles_required("school_admin", "accountant")
def inventory():
    sid = current_school_id()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "add_item":
            db.session.add(InventoryItem(
                school_id=sid,
                item_name=request.form.get("item_name", "").strip(),
                category=request.form.get("category", "Stationery"),
                quantity=request.form.get("quantity", 1, type=int),
                unit=request.form.get("unit", "pcs"),
                location=request.form.get("location", "Main Store"),
            ))
            db.session.commit()
            flash("Inventory item added.", "success")
        elif action == "edit_item":
            it = InventoryItem.query.filter_by(id=request.form.get("item_id", type=int), school_id=sid).first()
            if it:
                it.item_name = request.form.get("item_name", it.item_name).strip()
                it.category = request.form.get("category", it.category).strip()
                it.quantity = max(0, request.form.get("quantity", it.quantity, type=int) or 0)
                it.unit = request.form.get("unit", it.unit).strip()
                it.location = request.form.get("location", it.location).strip()
                db.session.commit()
                log_audit("edit_inventory_item", "InventoryItem", it.id, f"Updated item {it.item_name}")
                flash(f"Inventory item '{it.item_name}' updated.", "success")
        elif action == "issue_item":
            it = InventoryItem.query.filter_by(id=request.form.get("item_id", type=int), school_id=sid).first()
            qty = max(1, request.form.get("delta_qty", 1, type=int) or 1)
            if it:
                if it.quantity >= qty:
                    it.quantity -= qty
                    db.session.commit()
                    log_audit("issue_inventory_item", "InventoryItem", it.id, f"Issued {qty} {it.unit} of {it.item_name}")
                    flash(f"Issued {qty} {it.unit} of '{it.item_name}' (remaining: {it.quantity}).", "success")
                else:
                    flash(f"Insufficient stock for '{it.item_name}' (available: {it.quantity}).", "warning")
        elif action == "return_item":
            it = InventoryItem.query.filter_by(id=request.form.get("item_id", type=int), school_id=sid).first()
            qty = max(1, request.form.get("delta_qty", 1, type=int) or 1)
            if it:
                it.quantity += qty
                db.session.commit()
                log_audit("return_inventory_item", "InventoryItem", it.id, f"Returned {qty} {it.unit} of {it.item_name}")
                flash(f"Returned {qty} {it.unit} of '{it.item_name}' (stock now: {it.quantity}).", "success")
        elif action == "delete_item":
            it = InventoryItem.query.filter_by(id=request.form.get("item_id", type=int), school_id=sid).first()
            if it:
                nm = it.item_name
                db.session.delete(it)
                db.session.commit()
                log_audit("delete_inventory_item", "InventoryItem", it.id, f"Deleted inventory item {nm}")
                flash(f"Inventory item '{nm}' deleted.", "info")
        elif action == "add_asset":
            tag = f"AST-{Asset.query.filter_by(school_id=sid).count() + 101}"
            ast = Asset(
                school_id=sid,
                asset_tag=tag,
                name=request.form.get("name", "").strip(),
                category=request.form.get("category", "IT"),
                purchase_cost=request.form.get("purchase_cost", 0.0, type=float),
                condition="Good",
            )
            db.session.add(ast)
            db.session.commit()
            log_audit("add_asset", "Asset", ast.id, f"Registered asset {tag} ({ast.name})")
            flash(f"Asset {tag} registered.", "success")
        elif action == "edit_asset":
            ast = Asset.query.filter_by(id=request.form.get("asset_id", type=int), school_id=sid).first()
            if ast:
                ast.name = request.form.get("name", ast.name).strip()
                ast.category = request.form.get("category", ast.category).strip()
                ast.purchase_cost = max(0.0, request.form.get("purchase_cost", ast.purchase_cost, type=float) or 0.0)
                ast.condition = request.form.get("condition", ast.condition).strip()
                db.session.commit()
                log_audit("edit_asset", "Asset", ast.id, f"Updated asset {ast.asset_tag} ({ast.name})")
                flash(f"Asset {ast.asset_tag} updated.", "success")
        elif action == "delete_asset":
            ast = Asset.query.filter_by(id=request.form.get("asset_id", type=int), school_id=sid).first()
            if ast:
                nm = f"{ast.asset_tag} {ast.name}"
                db.session.delete(ast)
                db.session.commit()
                log_audit("delete_asset", "Asset", ast.id, f"Deleted asset {nm}")
                flash(f"Asset {nm} deleted.", "info")
        return redirect(url_for("operations.inventory"))

    return render_template(
        "admin/inventory.html",
        items=InventoryItem.query.filter_by(school_id=sid).all(),
        assets=Asset.query.filter_by(school_id=sid).all(),
    )


@operations_bp.route("/reports")
@roles_required("school_admin", "vice_principal", "accountant")
def reports():
    sid = current_school_id()
    students = Student.query.filter_by(school_id=sid, status="Active").all()
    gender_counts = {"Male": 0, "Female": 0, "Other": 0}
    category_counts = {}
    rte_count = 0
    for s in students:
        gender_counts[s.gender] = gender_counts.get(s.gender, 0) + 1
        category_counts[s.category] = category_counts.get(s.category, 0) + 1
        if s.is_rte:
            rte_count += 1
    from app.services.system.analytics_service import get_admin_analytics
    analytics = get_admin_analytics(sid)
    return render_template(
        "admin/reports.html",
        total_students=len(students),
        gender_counts=gender_counts,
        category_counts=category_counts,
        rte_count=rte_count,
        analytics=analytics,
    )
