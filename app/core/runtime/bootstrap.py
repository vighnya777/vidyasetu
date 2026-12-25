import os
from datetime import date, datetime, timedelta
from app.core.runtime.extensions import db
from app.models import (
    AcademicYear,
    Admission,
    Asset,
    AttendanceStudent,
    Book,
    CmsPage,
    Enquiry,
    Event,
    Exam,
    Expense,
    FeeStructure,
    Homework,
    HostelRoom,
    House,
    InventoryItem,
    Invoice,
    Mark,
    MessageLog,
    MessageTemplate,
    Notice,
    Parent,
    Payment,
    Permission,
    PtmSlot,
    Receipt,
    ReportCard,
    Role,
    Route,
    School,
    SchoolClass,
    Section,
    Staff,
    Student,
    StudentParent,
    Subject,
    TimetableSlot,
    TransportAssignment,
    User,
    Vehicle,
)


def ensure_database_ready(app):
    with app.app_context():
        db.create_all()
        migrations = [
            ("users", "email_verified", "BOOLEAN NOT NULL DEFAULT 1"),
            ("online_quizzes", "description", "TEXT DEFAULT ''"),
            ("online_quizzes", "scheduled_start", "DATETIME"),
            ("online_quizzes", "scheduled_end", "DATETIME"),
            ("online_quizzes", "passing_percentage", "FLOAT DEFAULT 40.0"),
            ("online_quizzes", "negative_marking", "FLOAT DEFAULT 0.0"),
            ("online_quizzes", "max_warnings", "INTEGER DEFAULT 3"),
            ("online_quizzes", "strict_proctoring", "BOOLEAN DEFAULT 1"),
            ("online_quizzes", "shuffle_questions", "BOOLEAN DEFAULT 0"),
            ("online_quizzes", "show_answers_after_submit", "BOOLEAN DEFAULT 1"),
            ("quiz_questions", "explanation", "TEXT DEFAULT ''"),
            ("quiz_attempts", "correct_count", "INTEGER DEFAULT 0"),
            ("quiz_attempts", "wrong_count", "INTEGER DEFAULT 0"),
            ("quiz_attempts", "unanswered_count", "INTEGER DEFAULT 0"),
            ("quiz_attempts", "answers_json", "TEXT DEFAULT '{}'"),
            ("quiz_attempts", "time_taken_seconds", "INTEGER DEFAULT 0"),
            ("quiz_attempts", "violation_count", "INTEGER DEFAULT 0"),
            ("quiz_attempts", "tab_switches", "INTEGER DEFAULT 0"),
            ("quiz_attempts", "fullscreen_exits", "INTEGER DEFAULT 0"),
            ("quiz_attempts", "copy_attempts", "INTEGER DEFAULT 0"),
            ("quiz_attempts", "devtools_attempts", "INTEGER DEFAULT 0"),
            ("quiz_attempts", "violation_log_json", "TEXT DEFAULT '[]'"),
            ("quiz_attempts", "flagged_for_cheating", "BOOLEAN DEFAULT 0"),
            ("quiz_attempts", "auto_submitted", "BOOLEAN DEFAULT 0"),
            ("quiz_attempts", "auto_submit_reason", "VARCHAR(120) DEFAULT ''"),
            ("quiz_attempts", "status", "VARCHAR(20) DEFAULT 'Submitted'"),
            ("quiz_attempts", "started_at", "DATETIME"),
        ]
        for tbl, col, ddl in migrations:
            try:
                cols = [row[1] for row in db.session.execute(db.text(f"PRAGMA table_info({tbl})")).fetchall()]
                if cols and col not in cols:
                    db.session.execute(db.text(f"ALTER TABLE {tbl} ADD COLUMN {col} {ddl}"))
                    db.session.commit()
            except Exception:
                db.session.rollback()
        if School.query.first():
            return

        # School (all branding pulled dynamically from DB)
        school = School(
            name=os.environ.get("DEFAULT_SCHOOL_NAME", "VidyaSetu"),
            slug="vidyasetu",
            tagline="Smart School. Brighter Future.",
            address="Plot 42, Vidya Nagar, Pune, Maharashtra 411038",
            phone="+919820011223",
            email="office@vidyasetu.in",
            website="https://vidyasetu.in",
            theme_color="#059669",
            sidebar_color="#0D3B26",
            academic_year_label="2026-27",
            working_days="Mon-Sat",
            timings="08:00 AM - 02:00 PM",
            plan_name="Enterprise",
            plan_expiry=date(2027, 3, 31),
        )
        db.session.add(school)
        db.session.flush()

        # Roles & Permissions
        role_defs = [
            ("Super Admin", "super_admin"),
            ("School Admin", "school_admin"),
            ("Vice Principal", "vice_principal"),
            ("Teacher", "teacher"),
            ("Accountant", "accountant"),
            ("Librarian", "librarian"),
            ("Transport Manager", "transport_manager"),
            ("Receptionist", "receptionist"),
            ("Parent", "parent"),
            ("Student", "student"),
        ]
        roles = {}
        for rname, rslug in role_defs:
            r = Role(school_id=school.id, name=rname, slug=rslug)
            db.session.add(r)
            db.session.flush()
            roles[rslug] = r

        for code, mod in [
            ("admissions.manage", "Admissions"),
            ("students.manage", "Students"),
            ("attendance.manage", "Attendance"),
            ("finance.manage", "Finance"),
            ("exams.manage", "Exams"),
            ("communication.manage", "Communication"),
            ("settings.manage", "Settings"),
        ]:
            db.session.add(Permission(code=code, module=mod, description=f"Manage {mod}"))

        # Core Staff & Admin Users
        def mk_user(name, email, phone, rslug, pwd):
            uname = email.split("@")[0].lower()
            u = User(school_id=school.id, role_id=roles[rslug].id, full_name=name, username=uname, email=email, phone=phone)
            u.set_password(pwd)
            db.session.add(u)
            db.session.flush()
            return u

        super_admin = mk_user("Rajesh Kumar", os.environ.get("DEFAULT_SUPERADMIN_EMAIL", "superadmin@vidyasetu.in"), "+919800000001", "super_admin", os.environ.get("DEFAULT_SUPERADMIN_PASSWORD", "admin123"))
        principal = mk_user("Dr. Meera Deshmukh", os.environ.get("DEFAULT_ADMIN_EMAIL", "principal@vidyasetu.in"), "+919800000002", "school_admin", os.environ.get("DEFAULT_ADMIN_PASSWORD", "principal123"))
        teacher1 = mk_user("Priya Kulkarni", "teacher@vidyasetu.in", "+919800000003", "teacher", "teacher123")
        teacher2 = mk_user("Amit Joshi", "amit.teacher@vidyasetu.in", "+919800000004", "teacher", "teacher123")
        accountant = mk_user("Suresh Patil", "accountant@vidyasetu.in", "+919800000005", "accountant", "accountant123")
        librarian = mk_user("Neha Rao", "librarian@vidyasetu.in", "+919800000006", "librarian", "librarian123")
        receptionist = mk_user("Kavita Nair", "frontdesk@vidyasetu.in", "+919800000007", "receptionist", "frontdesk123")

        # Staff Profiles
        for idx, (u, desig, dept, sal) in enumerate([
            (principal, "Principal", "Administration", 75000),
            (teacher1, "Senior Mathematics Teacher", "Academics", 42000),
            (teacher2, "Science Teacher", "Academics", 38000),
            (accountant, "Senior Accountant", "Finance", 40000),
            (librarian, "Chief Librarian", "Library", 32000),
            (receptionist, "Front Desk Executive", "Admissions", 26000),
        ], start=101):
            db.session.add(Staff(
                school_id=school.id,
                user_id=u.id,
                employee_code=f"EMP-{idx}",
                full_name=u.full_name,
                designation=desig,
                department=dept,
                qualification="M.Ed / B.Ed",
                phone=u.phone,
                email=u.email,
                dob=date(1986, 6, 15),
                joining_date=date(2022, 4, 1),
                basic_salary=sal,
            ))

        # Academic Year
        db.session.add(AcademicYear(
            school_id=school.id, name="2026-27", start_date=date(2026, 4, 1), end_date=date(2027, 3, 31), is_current=True
        ))

        # Houses
        houses = []
        for hname, hcol, pts in [
            ("Emerald House", "#059669", 420),
            ("Amber House", "#F59E0B", 385),
            ("Sapphire House", "#2563EB", 360),
            ("Ruby House", "#DC2626", 340),
        ]:
            h = House(school_id=school.id, name=hname, color=hcol, points=pts)
            db.session.add(h)
            houses.append(h)
        db.session.flush()

        # Classes 1-10 with A/B sections
        classes = {}
        sections = {}
        for i in range(1, 11):
            c = SchoolClass(school_id=school.id, name=f"Class {i}", numeric_order=i, seat_capacity=80)
            db.session.add(c)
            db.session.flush()
            classes[i] = c
            for sec_name in ("A", "B"):
                s = Section(
                    school_id=school.id,
                    class_id=c.id,
                    name=sec_name,
                    room_no=f"R-{i}{sec_name}",
                    class_teacher_id=teacher1.id if (i == 5 and sec_name == "A") else teacher2.id,
                )
                db.session.add(s)
                db.session.flush()
                sections[(i, sec_name)] = s

            db.session.add(FeeStructure(
                school_id=school.id,
                class_id=c.id,
                name="Monthly Tuition Fee",
                category="Tuition",
                amount=2500.0 if i <= 5 else 3200.0,
                frequency="Monthly",
            ))

        # Subjects
        subj_names = [("English", "ENG"), ("Mathematics", "MATH"), ("Science", "SCI"), ("Hindi", "HIN"), ("Social Science", "SST")]
        subjects = {}
        for sname, scode in subj_names:
            sub = Subject(school_id=school.id, name=sname, code=scode, max_marks=100, pass_marks=35)
            db.session.add(sub)
            db.session.flush()
            subjects[sname] = sub

        # Hero Student: Aarav Sharma (Class 5-A, Roll 1042)
        aarav_parent_user = mk_user("Vikram Sharma", "parent@vidyasetu.in", "+919876543210", "parent", "parent123")
        aarav_parent = Parent(
            school_id=school.id,
            user_id=aarav_parent_user.id,
            father_name="Vikram Sharma",
            mother_name="Anjali Sharma",
            primary_mobile="+919876543210",
            whatsapp_number="+919876543210",
            email="vikram.sharma@example.com",
            address="Flat 304, Green Park, Kothrud, Pune",
        )
        db.session.add(aarav_parent)
        db.session.flush()

        aarav_user = mk_user("Aarav Sharma", "aarav.1042@vidyasetu.in", "+919876543210", "student", "student123")
        aarav = Student(
            school_id=school.id,
            user_id=aarav_user.id,
            admission_no="ADM-2026-1042",
            roll_number="1042",
            first_name="Aarav",
            last_name="Sharma",
            gender="Male",
            dob=date(2016, date.today().month, date.today().day),
            blood_group="B+",
            category="General",
            class_id=classes[5].id,
            section_id=sections[(5, "A")].id,
            house_id=houses[0].id,
            address="Flat 304, Green Park, Kothrud, Pune",
        )
        db.session.add(aarav)
        db.session.flush()
        db.session.add(StudentParent(school_id=school.id, student_id=aarav.id, parent_id=aarav_parent.id))

        # Aarav December Fee Due ₹2,500 + one paid November invoice
        db.session.add(Invoice(
            school_id=school.id,
            invoice_no="INV-2026-5001",
            student_id=aarav.id,
            fee_label="December Fees",
            total_amount=2500.0,
            due_date=date(2026, 12, 10),
            status="Due",
        ))
        nov_inv = Invoice(
            school_id=school.id,
            invoice_no="INV-2026-4901",
            student_id=aarav.id,
            fee_label="November Fees",
            total_amount=2500.0,
            paid_amount=2500.0,
            due_date=date(2026, 11, 10),
            status="Paid",
        )
        db.session.add(nov_inv)
        db.session.flush()
        nov_pay = Payment(
            school_id=school.id,
            invoice_id=nov_inv.id,
            student_id=aarav.id,
            amount=2500.0,
            mode="UPI",
            status="Success",
            gateway="Mock",
            gateway_payment_id="PAY-DEMO9842",
        )
        db.session.add(nov_pay)
        db.session.flush()
        db.session.add(Receipt(
            school_id=school.id,
            receipt_no="VS-2026-9842",
            payment_id=nov_pay.id,
            student_id=aarav.id,
            amount=2500.0,
            mode="UPI",
            sent_whatsapp=True,
        ))

        # 63 more demo students (41 more in Class 5-A so Class 5-A has 42 students: 38 present, 4 absent)
        first_names = [
            "Diya", "Rohan", "Ananya", "Ishaan", "Priya", "Vihaan", "Kavya", "Arjun",
            "Meera", "Kabir", "Rhea", "Aditya", "Saanvi", "Vivaan", "Myra", "Atharv",
            "Tanvi", "Reyansh", "Ira", "Shaurya", "Aadhya", "Pranav", "Nisha", "Omkar",
        ]
        last_names = ["Patel", "Deshmukh", "Iyer", "Verma", "Nair", "Kapoor", "Kulkarni", "Joshi", "Rao", "Singh"]

        class5a_students = [aarav]
        all_students = [aarav]
        for idx in range(1, 64):
            fn = first_names[idx % len(first_names)]
            ln = last_names[idx % len(last_names)]
            if idx <= 41:
                c_num, s_let = 5, "A"
            else:
                c_num = ((idx - 42) % 10) + 1
                s_let = "B" if c_num == 5 else "A"
            roll = str(1000 + idx if (1000 + idx) != 1042 else 1142)
            phone = f"+9198765{40000 + idx}"

            p = Parent(
                school_id=school.id,
                father_name=f"Mr. {ln} {idx}",
                mother_name=f"Mrs. {ln} {idx}",
                primary_mobile=phone,
                whatsapp_number=phone,
                email=f"parent{idx}@example.com",
            )
            db.session.add(p)
            db.session.flush()

            st = Student(
                school_id=school.id,
                admission_no=f"ADM-2026-{roll}",
                roll_number=roll,
                first_name=fn,
                last_name=ln,
                gender="Female" if idx % 2 == 1 else "Male",
                dob=date(2015 + (idx % 4), ((idx % 12) + 1), ((idx % 25) + 1)),
                blood_group=["A+", "B+", "O+", "AB+"][idx % 4],
                category="RTE" if idx % 15 == 0 else ("OBC" if idx % 4 == 0 else "General"),
                is_rte=(idx % 15 == 0),
                class_id=classes[c_num].id,
                section_id=sections[(c_num, s_let)].id,
                house_id=houses[idx % 4].id,
            )
            db.session.add(st)
            db.session.flush()
            db.session.add(StudentParent(school_id=school.id, student_id=st.id, parent_id=p.id))
            all_students.append(st)
            if c_num == 5 and s_let == "A":
                class5a_students.append(st)

            # Sample invoices (mix of Paid and Due)
            inv_amt = 2500.0 if c_num <= 5 else 3200.0
            is_paid = idx % 3 != 0
            inv = Invoice(
                school_id=school.id,
                invoice_no=f"INV-2026-{6000 + idx}",
                student_id=st.id,
                fee_label="December Fees",
                total_amount=inv_amt,
                paid_amount=inv_amt if is_paid else 0.0,
                due_date=date(2026, 12, 10),
                status="Paid" if is_paid else "Due",
            )
            db.session.add(inv)
            if is_paid:
                db.session.flush()
                pay = Payment(
                    school_id=school.id,
                    invoice_id=inv.id,
                    student_id=st.id,
                    amount=inv_amt,
                    mode="UPI" if idx % 2 == 0 else "Cash",
                    status="Success",
                    gateway="Mock",
                )
                db.session.add(pay)
                db.session.flush()
                db.session.add(Receipt(
                    school_id=school.id,
                    receipt_no=f"VS-2026-{7000 + idx}",
                    payment_id=pay.id,
                    student_id=st.id,
                    amount=inv_amt,
                    mode=pay.mode,
                ))

        # Today's attendance in Class 5-A: 38 Present, 4 Absent
        today = date.today()
        for idx, st in enumerate(class5a_students):
            status = "Absent" if idx >= 38 else "Present"
            db.session.add(AttendanceStudent(
                school_id=school.id,
                student_id=st.id,
                class_id=st.class_id,
                section_id=st.section_id,
                attendance_date=today,
                status=status,
                marked_by=teacher1.id,
            ))

        # Mid-Term Exam for Class 5 + Aarav Sharma exact marks (455/500, 91%, PASS)
        exam = Exam(
            school_id=school.id,
            name="Mid-Term Examination 2026",
            exam_type="Mid-Term",
            class_id=classes[5].id,
            start_date=date(2026, 10, 12),
            end_date=date(2026, 10, 20),
            is_published=True,
            published_at=datetime.utcnow(),
        )
        db.session.add(exam)
        db.session.flush()

        aarav_marks = {
            "English": 92,
            "Mathematics": 95,
            "Science": 91,
            "Hindi": 88,
            "Social Science": 89,
        }
        for sname, val in aarav_marks.items():
            db.session.add(Mark(
                school_id=school.id,
                exam_id=exam.id,
                student_id=aarav.id,
                subject_id=subjects[sname].id,
                marks_obtained=val,
                max_marks=100,
                grade="A+" if val >= 90 else "A",
                entered_by=teacher1.id,
            ))
        db.session.add(ReportCard(
            school_id=school.id,
            exam_id=exam.id,
            student_id=aarav.id,
            total_obtained=455,
            total_max=500,
            percentage=91.0,
            overall_grade="A+",
            result_status="PASS",
            class_rank=1,
            attendance_pct=95.0,
            teacher_remarks="Outstanding academic performance and active participation in class.",
        ))

        # Pending & Approved Admissions
        for app_no, sname, cls_lbl, phone, st_lbl in [
            ("VS-2026-0141", "Rohan Kulkarni", "Class 6", "+919876543211", "Pending"),
            ("VS-2026-0142", "Diya Patel", "Class 8", "+919123456789", "Approved"),
            ("VS-2026-0143", "Kabir Singh", "Class 4", "+918765432109", "Pending"),
            ("VS-2026-0144", "Rhea Nair", "Class 10", "+919812345678", "Approved"),
            ("VS-2026-0145", "Ishaan Verma", "Class 1", "+919543210987", "Pending"),
        ]:
            db.session.add(Admission(
                school_id=school.id,
                application_no=app_no,
                student_name=sname,
                class_applying=cls_lbl,
                class_id=classes[int(cls_lbl.split()[-1])].id,
                father_name=f"Parent of {sname}",
                parent_whatsapp=phone,
                status=st_lbl,
            ))

        db.session.add(Enquiry(
            school_id=school.id,
            student_name="Anvi Gokhale",
            class_applying="Class 3",
            parent_name="Prasad Gokhale",
            parent_whatsapp="+919822334455",
            source="Website",
            status="New",
            follow_up_date=today + timedelta(days=2),
        ))

        # Notices, Templates, Sample Message Logs
        db.session.add(Notice(
            school_id=school.id,
            title="Winter Vacation & Republic Day Preparation",
            content="School will remain closed on 26 December for Winter Break. Classes resume on 2 January 2027 at 8:00 AM.",
            category="Holiday",
            audience="All Parents",
            is_public=True,
            sent_at=datetime.utcnow(),
            recipients_count=64,
        ))
        for tcode, tname, tbody in [
            ("admission_confirmation", "Admission Confirmation", "Application {{app_no}} received for {{student_name}}."),
            ("fee_reminder", "Fee Due Reminder", "Dear Parent, {{fee_label}} of INR {{amount}} for {{student_name}} is due on {{due_date}}."),
            ("fee_receipt", "Fee Receipt", "Payment of INR {{amount}} received. Receipt No: {{receipt_no}}."),
            ("absence_alert", "Daily Absence Alert", "{{student_name}} was marked ABSENT today."),
            ("result_published", "Result Published", "{{exam_name}} result is live. Verify via OTP to download report card."),
            ("birthday_wish", "Birthday Greeting", "Happy Birthday {{student_name}}!"),
        ]:
            db.session.add(MessageTemplate(school_id=school.id, code=tcode, name=tname, body=tbody))

        db.session.add(MessageLog(
            school_id=school.id,
            channel="WhatsApp",
            recipient_name="Vikram Sharma",
            to_address="+919876543210",
            template_code="fee_reminder",
            body="Dear Parent, December fees of INR 2,500 for Aarav Sharma (Class 5-A) are due on 10 December.",
            status="Mock Preview",
            provider_id="MOCK-WA",
        ))

        # Timetable, Homework, PTM
        for pno, (sname, stime, etime) in enumerate([
            ("English", "08:30", "09:15"),
            ("Mathematics", "09:15", "10:00"),
            ("Science", "10:15", "11:00"),
            ("Hindi", "11:00", "11:45"),
            ("Social Science", "11:45", "12:30"),
        ], start=1):
            db.session.add(TimetableSlot(
                school_id=school.id,
                class_id=classes[5].id,
                section_id=sections[(5, "A")].id,
                day_of_week="Monday",
                period_no=pno,
                start_time=stime,
                end_time=etime,
                subject_id=subjects[sname].id,
                teacher_id=teacher1.id if pno % 2 == 1 else teacher2.id,
                room_no="R-5A",
            ))

        db.session.add(Homework(
            school_id=school.id,
            class_id=classes[5].id,
            section_id=sections[(5, "A")].id,
            subject_id=subjects["Mathematics"].id,
            teacher_id=teacher1.id,
            title="Fractions & Decimals Practice Sheet",
            description="Solve Exercise 5.2 questions 1 to 10 in your notebook.",
            due_date=today + timedelta(days=2),
        ))
        db.session.add(PtmSlot(
            school_id=school.id,
            title="Class 5-A Term Review PTM",
            slot_date=today + timedelta(days=5),
            start_time="10:00 AM",
            end_time="12:30 PM",
            teacher_id=teacher1.id,
            class_id=classes[5].id,
        ))

        # Library, Transport, Hostel, Expenses, Events, Inventory, CMS
        for btitle, bauth, bisbn in [
            ("NCERT Mathematics Class 5", "NCERT", "978-8174506481"),
            ("Wings of Fire (Young Readers)", "A.P.J. Abdul Kalam", "978-8173711466"),
            ("Science Encyclopedia for Schools", "DK Publishing", "978-0241186787"),
        ]:
            db.session.add(Book(school_id=school.id, title=btitle, author=bauth, isbn=bisbn, rack_no="R-1", total_copies=5, available_copies=5))

        veh = Vehicle(
            school_id=school.id,
            registration_no="MH-12-VS-2026",
            capacity=40,
            driver_name="Ramesh Pawar",
            driver_phone="+919811223344",
            insurance_expiry=date(2027, 6, 30),
            fitness_expiry=date(2027, 8, 15),
        )
        db.session.add(veh)
        db.session.flush()
        rt = Route(
            school_id=school.id,
            name="Route 1 — Kothrud & Paud Road",
            stops="Kothrud Stand, Karve Statue, Paud Phata, VidyaSetu Campus",
            monthly_fee=1200.0,
            vehicle_id=veh.id,
        )
        db.session.add(rt)
        db.session.flush()
        db.session.add(TransportAssignment(school_id=school.id, student_id=aarav.id, route_id=rt.id, pickup_stop="Kothrud Stand"))

        db.session.add(HostelRoom(school_id=school.id, block_name="Block A", room_no="101", capacity=4, occupied=0, monthly_fee=4500.0, warden_name="Mr. Kulkarni"))
        db.session.add(Expense(school_id=school.id, title="Smartboard & Lab Equipment", category="Maintenance", vendor_name="EduTech Supplies", amount=18500.0, expense_date=today - timedelta(days=3)))
        db.session.add(Expense(school_id=school.id, title="Campus Electricity Bill", category="Utilities", vendor_name="MSEDCL", amount=12400.0, expense_date=today - timedelta(days=5)))
        db.session.add(Event(school_id=school.id, title="Annual Sports Day 2026", category="Sports", event_date=today + timedelta(days=12), venue="Main Playground", description="Inter-house athletics and march past."))
        db.session.add(Event(school_id=school.id, title="Science & Robotics Exhibition", category="Academic", event_date=today + timedelta(days=20), venue="School Auditorium", description="Student STEM models and live demonstrations."))
        db.session.add(InventoryItem(school_id=school.id, item_name="Whiteboard Markers Box", category="Stationery", quantity=45, unit="boxes", location="Admin Store"))
        db.session.add(Asset(school_id=school.id, asset_tag="AST-101", name="Interactive Smartboard Lab-1", category="IT", purchase_cost=95000.0))

        for slug, title, body in [
            ("about", "About VidyaSetu", "VidyaSetu is committed to holistic academic excellence, strong character building, and modern digital transparency for every parent and student."),
            ("facilities", "Campus Facilities", "Smart digital classrooms, modern STEM & Robotics laboratory, 10,000+ book library, GPS-ready school transport, CCTV-monitored campus, and expansive sports grounds."),
            ("gallery", "Campus Life & Gallery", "Highlights from our Annual Science Fair, Inter-House Sports Meet, Independence Day Celebration, and Robotics Olympiad."),
        ]:
            db.session.add(CmsPage(school_id=school.id, slug=slug, title=title, body=body))

        db.session.commit()

        # Smart Suite v2 Demo Data
        from app.models import (
            AttendanceScanLog,
            OnlineQuiz,
            QuizQuestion,
            StudyMaterial,
            HomeworkSubmission,
            CertificateRequest,
            TransportTripAlert,
            ActivityFee,
        )
        if not AttendanceScanLog.query.filter_by(school_id=school.id).first():
            db.session.add(AttendanceScanLog(
                school_id=school.id, student_id=aarav.id, scan_date=date.today(),
                scan_type="IN", method="QR", device_label="Main Gate Scanner", parent_notified=True
            ))
        math_sub = Subject.query.filter_by(school_id=school.id, name="Mathematics").first() or Subject.query.filter_by(school_id=school.id).first()
        if math_sub and not OnlineQuiz.query.filter_by(school_id=school.id).first():
            qz = OnlineQuiz(
                school_id=school.id, class_id=aarav.class_id, subject_id=math_sub.id,
                title="Class 5 Mathematics Weekly Quiz", duration_minutes=15, is_published=True
            )
            db.session.add(qz)
            db.session.flush()
            for qt, a, b, c, d, corr in [
                ("What is 15 x 12?", "160", "180", "175", "190", "B"),
                ("Which fraction is equivalent to 1/2?", "2/5", "3/6", "4/9", "5/8", "B"),
                ("Perimeter of a square with side 9 cm?", "18 cm", "27 cm", "36 cm", "81 cm", "C"),
            ]:
                db.session.add(QuizQuestion(
                    quiz_id=qz.id, question_text=qt, option_a=a, option_b=b, option_c=c, option_d=d, correct_option=corr, marks=2.0
                ))
        if math_sub and not StudyMaterial.query.filter_by(school_id=school.id).first():
            db.session.add(StudyMaterial(
                school_id=school.id, class_id=aarav.class_id, subject_id=math_sub.id,
                title="Fractions & Decimals Revision Notes", description="Chapter 5 summary worksheet and solved examples.",
                resource_url="https://ncert.nic.in/textbook.php"
            ))
        if not CertificateRequest.query.filter_by(school_id=school.id).first():
            db.session.add(CertificateRequest(
                school_id=school.id, student_id=aarav.id, cert_type="Bonafide",
                reason="Scholarship Application", status="Approved", certificate_no="CERT-2026-0101"
            ))
        if not ActivityFee.query.filter_by(school_id=school.id).first():
            db.session.add(ActivityFee(
                school_id=school.id, student_id=aarav.id, category="Uniform",
                item_label="Winter Blazer & House T-Shirt Set", amount=1450.0, status="Paid",
                payment_mode="UPI", receipt_no="ACT-2026-0501", paid_at=datetime.utcnow()
            ))
            db.session.add(ActivityFee(
                school_id=school.id, student_id=aarav.id, category="Picnic / Excursion",
                item_label="Annual Science Museum Trip", amount=650.0, status="Due"
            ))
        first_route = Route.query.filter_by(school_id=school.id).first()
        if first_route and not TransportTripAlert.query.filter_by(school_id=school.id).first():
            db.session.add(TransportTripAlert(
                school_id=school.id, route_id=first_route.id, student_id=aarav.id,
                alert_type="Boarded Bus", stop_name="Vidya Nagar Gate",
                message="Aarav Sharma boarded morning school bus.", notified_count=1
            ))
        db.session.commit()
