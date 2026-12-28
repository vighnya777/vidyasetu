from sqlalchemy.orm import joinedload
from app.core.runtime.cache import cache_get, cache_set
from collections import defaultdict
from datetime import date, datetime, timedelta
from app.core.runtime.extensions import db
from app.models import (
    AttendanceStudent,
    Book,
    BookIssue,
    Homework,
    Invoice,
    OnlineQuiz,
    Payment,
    QuizAttempt,
    ReportCard,
    ResultSession,
    Role,
    SchoolClass,
    Section,
    Student,
    StudentResultRecord,
    StudyMaterial,
    Subject,
    TimetableSlot,
    User,
)


def get_admin_analytics(school_id: int, use_cache: bool = True):
    cache_key = f'admin_analytics:{school_id}'
    if use_cache:
        cached = cache_get(cache_key)
        if cached is not None:
            return cached
    """Build lightweight chart datasets for Admin Dashboard & Reports Hub."""
    today = date.today()
    start_30 = today - timedelta(days=29)

    # 1. Attendance Trend (30 days)
    att_rows = (
        AttendanceStudent.query.filter(
            AttendanceStudent.school_id == school_id,
            AttendanceStudent.attendance_date >= start_30,
        ).all()
    )
    by_day = defaultdict(lambda: [0, 0])  # [present_or_late, total]
    for r in att_rows:
        by_day[r.attendance_date][1] += 1
        if r.status in ("Present", "Late"):
            by_day[r.attendance_date][0] += 1

    att_labels, att_values = [], []
    if by_day:
        for d in sorted(by_day.keys()):
            p_cnt, tot = by_day[d]
            att_labels.append(d.strftime("%d %b"))
            att_values.append(round((p_cnt / tot) * 100, 1) if tot else 0.0)
    else:
        for offset in range(6, -1, -1):
            d = today - timedelta(days=offset)
            att_labels.append(d.strftime("%d %b"))
            att_values.append(0.0)

    # 2. Fee Collection by Month (last 6 months)
    months = []
    y, m = today.year, today.month
    for _ in range(6):
        months.append((y, m))
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    months.reverse()
    month_totals = {(yr, mo): 0.0 for yr, mo in months}
    payments = Payment.query.filter_by(school_id=school_id, status="Success").all()
    for p in payments:
        dt = p.created_at
        if dt and (dt.year, dt.month) in month_totals:
            month_totals[(dt.year, dt.month)] += float(p.amount or 0.0)

    fee_labels = [date(yr, mo, 1).strftime("%b %y") for yr, mo in months]
    fee_values = [round(month_totals[(yr, mo)], 2) for yr, mo in months]

    # 3. Result % Distribution (Official Results + legacy ReportCards)
    buckets = {"<40%": 0, "40-59%": 0, "60-74%": 0, "75-89%": 0, "90%+": 0}
    class_scores = defaultdict(list)

    official_records_count = 0
    mcq_records_count = 0
    pub_sessions = {
        s.id: s
        for s in ResultSession.query.filter(
            ResultSession.school_id == school_id,
            ResultSession.status.in_(("Published", "Locked")),
        ).all()
    }
    active_st_ids = {
        r[0]
        for r in db.session.query(Student.id).filter_by(school_id=school_id, status="Active").all()
    }
    if pub_sessions:
        recs = StudentResultRecord.query.filter(
            StudentResultRecord.session_id.in_(list(pub_sessions.keys())),
            StudentResultRecord.student_id.in_(active_st_ids or {-1}),
            db.or_(
                StudentResultRecord.result_status.is_(None),
                StudentResultRecord.result_status.notin_(("Withheld", "Pending", "Draft")),
            ),
        ).all()
        cls_map = {c.id: c.name for c in SchoolClass.query.filter_by(school_id=school_id).all()}
        for rec in recs:
            pct = float(rec.percentage or 0.0)
            _bucket_pct(buckets, pct)
            official_records_count += 1
            sess = pub_sessions.get(rec.session_id)
            if sess:
                class_scores[cls_map.get(sess.class_id, f"Class {sess.class_id}")].append(pct)

    # Also include legacy published ReportCards for active students if any
    rcs = (
        ReportCard.query.options(
            joinedload(ReportCard.exam),
            joinedload(ReportCard.student).joinedload(Student.school_class),
        )
        .filter(
            ReportCard.school_id == school_id,
            ReportCard.student_id.in_(active_st_ids or {-1}),
        )
        .all()
    )
    for rc in rcs:
        if rc.exam and rc.exam.is_published:
            pct = float(rc.percentage or 0.0)
            _bucket_pct(buckets, pct)
            official_records_count += 1
            cname = rc.student.school_class.name if (rc.student and rc.student.school_class) else "General"
            class_scores[cname].append(pct)

    # Also include published non-archived Online MCQ Quiz results for active students
    pub_quizzes = {
        q.id: q
        for q in OnlineQuiz.query.filter_by(school_id=school_id, is_published=True, results_published=True).all()
        if not getattr(q, "is_archived", False) and (getattr(q, "visibility", "all_class") or "all_class") != "hidden"
    }
    if pub_quizzes:
        cls_map_q = {c.id: c.name for c in SchoolClass.query.filter_by(school_id=school_id).all()}
        q_atts = (
            QuizAttempt.query.filter(
                QuizAttempt.school_id == school_id,
                QuizAttempt.quiz_id.in_(list(pub_quizzes.keys())),
                QuizAttempt.student_id.in_(active_st_ids or {-1}),
                QuizAttempt.status.in_(("Submitted", "Auto-Submitted")),
                QuizAttempt.superseded_by_id.is_(None),
            )
            .order_by(QuizAttempt.id.desc())
            .all()
        )
        best_by_pair = {}
        for att in q_atts:
            key = (att.quiz_id, att.student_id)
            prev = best_by_pair.get(key)
            if prev is None or float(att.score or 0.0) > float(prev.score or 0.0):
                best_by_pair[key] = att
        for (qid, _stid), att in best_by_pair.items():
            pct = float(att.percentage or 0.0)
            _bucket_pct(buckets, pct)
            mcq_records_count += 1
            qz = pub_quizzes.get(qid)
            cname = cls_map_q.get(qz.class_id, f"Class {qz.class_id}") if (qz and qz.class_id) else "General"
            class_scores[cname].append(pct)

    # 4. Class-wise average %
    class_avg_labels = sorted(class_scores.keys())
    class_avg_values = [
        round(sum(class_scores[c]) / len(class_scores[c]), 1) for c in class_avg_labels
    ]

    result_payload = {
        "attendance_30d": {"labels": att_labels, "values": att_values},
        "fee_monthly": {"labels": fee_labels, "values": fee_values},
        "result_dist": {"labels": list(buckets.keys()), "values": list(buckets.values())},
        "class_avg": {"labels": class_avg_labels, "values": class_avg_values},
        "published_records_count": sum(buckets.values()),
        "official_records_count": official_records_count,
        "mcq_records_count": mcq_records_count,
    }
    cache_set(cache_key, result_payload, ttl_seconds=20.0)
    return result_payload


def _bucket_pct(buckets, pct):
    if pct < 40:
        buckets["<40%"] += 1
    elif pct < 60:
        buckets["40-59%"] += 1
    elif pct < 75:
        buckets["60-74%"] += 1
    elif pct < 90:
        buckets["75-89%"] += 1
    else:
        buckets["90%+"] += 1


def seed_demo_campus_data(school_id, class_id=None, actor_user_id=None):
    """Idempotently seed clearly marked [DEMO] campus data for one active class (100% deletable)."""
    # Pick a class that has at least 1 active student
    target_student = None
    if class_id:
        target_student = Student.query.filter_by(school_id=school_id, class_id=class_id, status="Active").first()
    if not target_student:
        target_student = Student.query.filter_by(school_id=school_id, status="Active").first()
    if not target_student:
        return {"ok": False, "message": "No active student found to seed demo data."}

    cid = target_student.class_id
    sec_id = target_student.section_id
    students = Student.query.filter_by(school_id=school_id, class_id=cid, status="Active").all()

    subjects = Subject.query.filter_by(school_id=school_id).limit(4).all()
    if not subjects:
        s1 = Subject(school_id=school_id, name="Engineering Mathematics III", code="EM3")
        s2 = Subject(school_id=school_id, name="Data Structures", code="DS201")
        s3 = Subject(school_id=school_id, name="Digital Electronics", code="DE202")
        db.session.add_all([s1, s2, s3])
        db.session.flush()
        subjects = [s1, s2, s3]

    teacher_role = Role.query.filter_by(slug="teacher").first()
    teacher = User.query.filter_by(school_id=school_id, role_id=teacher_role.id).first() if teacher_role else None
    teacher_id = teacher.id if teacher else actor_user_id

    created = {"timetable": 0, "homework": 0, "material": 0, "library": 0, "attendance": 0, "invoice": 0}

    # 1. Timetable periods (Mon-Sat, 2 periods/day including today)
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    if not TimetableSlot.query.filter_by(school_id=school_id, section_id=sec_id, room_no="[DEMO] LH-101").first():
        for idx, day in enumerate(days):
            subj = subjects[idx % len(subjects)]
            db.session.add(TimetableSlot(
                school_id=school_id,
                class_id=cid,
                section_id=sec_id,
                day_of_week=day,
                period_no=1,
                start_time="09:00",
                end_time="10:00",
                subject_id=subj.id,
                teacher_id=teacher_id,
                room_no="[DEMO] LH-101",
            ))
            subj2 = subjects[(idx + 1) % len(subjects)]
            db.session.add(TimetableSlot(
                school_id=school_id,
                class_id=cid,
                section_id=sec_id,
                day_of_week=day,
                period_no=2,
                start_time="10:15",
                end_time="11:15",
                subject_id=subj2.id,
                teacher_id=teacher_id,
                room_no="[DEMO] LH-102",
            ))
            created["timetable"] += 2

    # 2. Assignment / Homework
    if not Homework.query.filter_by(school_id=school_id, class_id=cid, title="[DEMO] Fourier Series & Transforms Problem Set").first():
        db.session.add(Homework(
            school_id=school_id,
            class_id=cid,
            section_id=sec_id,
            subject_id=subjects[0].id,
            teacher_id=teacher_id,
            title="[DEMO] Fourier Series & Transforms Problem Set",
            description="Solve questions 1-5 on odd/even Fourier expansions and upload a PDF or photo of your workings.",
            due_date=date.today() + timedelta(days=5),
            max_marks=20.0,
            kind="Assignment",
        ))
        created["homework"] = 1

    # 3. Study Material
    if not StudyMaterial.query.filter_by(school_id=school_id, class_id=cid, title="[DEMO] Engineering Maths III — Unit 1 Lecture Notes").first():
        db.session.add(StudyMaterial(
            school_id=school_id,
            class_id=cid,
            subject_id=subjects[0].id,
            title="[DEMO] Engineering Maths III — Unit 1 Lecture Notes",
            description="Concise summary of Fourier series, half-range expansions, and Laplace transforms.",
            resource_url="https://en.wikipedia.org/wiki/Fourier_series",
            uploaded_by=teacher_id,
            downloads_count=0,
        ))
        created["material"] = 1

    # 4. Library book + 1 active overdue issue (so fine calculation is live)
    demo_book = Book.query.filter_by(school_id=school_id, isbn="DEMO-978-0131103627").first()
    if not demo_book:
        demo_book = Book(
            school_id=school_id,
            title="[DEMO] Advanced Engineering Mathematics (Kreyszig)",
            author="Erwin Kreyszig",
            isbn="DEMO-978-0131103627",
            category="Mathematics",
            rack_no="D-01",
            total_copies=2,
            available_copies=1,
        )
        db.session.add(demo_book)
        db.session.flush()
    if not BookIssue.query.filter_by(school_id=school_id, book_id=demo_book.id, student_id=target_student.id).first():
        db.session.add(BookIssue(
            school_id=school_id,
            book_id=demo_book.id,
            student_id=target_student.id,
            issue_date=date.today() - timedelta(days=18),
            due_date=date.today() - timedelta(days=4),  # 4 days overdue -> ₹20 fine at ₹5/day
            fine_amount=0.0,
            status="Issued",
        ))
        created["library"] = 1

    # 5. Attendance for 5 days (with subject_id for subject-wise %)
    statuses = ["Present", "Present", "Late", "Absent", "Present"]
    for st in students:
        for i in range(5):
            att_date = date.today() - timedelta(days=i + 1)
            exists = AttendanceStudent.query.filter_by(
                school_id=school_id, student_id=st.id, attendance_date=att_date
            ).first()
            if not exists:
                db.session.add(AttendanceStudent(
                    school_id=school_id,
                    student_id=st.id,
                    class_id=st.class_id,
                    section_id=st.section_id,
                    subject_id=subjects[i % len(subjects)].id,
                    attendance_date=att_date,
                    status=statuses[i],
                    marked_by=teacher_id,
                    remarks="[DEMO]",
                ))
                created["attendance"] += 1

    # 6. Demo Fee Invoice if student has no invoices
    if not Invoice.query.filter_by(school_id=school_id, student_id=target_student.id).first():
        db.session.add(Invoice(
            school_id=school_id,
            invoice_no=f"DEMO-INV-{target_student.id}-01",
            student_id=target_student.id,
            fee_label="[DEMO] Semester Tuition & Lab Fee",
            total_amount=12500.0,
            discount_amount=0.0,
            late_fee=0.0,
            paid_amount=0.0,
            due_date=date.today() + timedelta(days=10),
            status="Unpaid",
        ))
        created["invoice"] = 1

    db.session.commit()
    return {"ok": True, "created": created, "student_name": target_student.full_name}


def clear_demo_campus_data(school_id):
    """Remove all clearly marked [DEMO] records without affecting real campus data."""
    TimetableSlot.query.filter(
        TimetableSlot.school_id == school_id, TimetableSlot.room_no.like("[DEMO]%")
    ).delete(synchronize_session=False)
    Homework.query.filter(
        Homework.school_id == school_id, Homework.title.like("[DEMO]%")
    ).delete(synchronize_session=False)
    StudyMaterial.query.filter(
        StudyMaterial.school_id == school_id, StudyMaterial.title.like("[DEMO]%")
    ).delete(synchronize_session=False)
    demo_books = Book.query.filter(
        Book.school_id == school_id, Book.isbn.like("DEMO-%")
    ).all()
    for b in demo_books:
        BookIssue.query.filter_by(book_id=b.id).delete(synchronize_session=False)
        db.session.delete(b)
    AttendanceStudent.query.filter(
        AttendanceStudent.school_id == school_id, AttendanceStudent.remarks == "[DEMO]"
    ).delete(synchronize_session=False)
    Invoice.query.filter(
        Invoice.school_id == school_id, Invoice.invoice_no.like("DEMO-INV-%")
    ).delete(synchronize_session=False)
    db.session.commit()
    return True
