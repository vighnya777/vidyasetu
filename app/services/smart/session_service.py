"""Server-authoritative Test Sessions / Sections engine for Online MCQ Exams."""
import json
from datetime import datetime, timedelta
from app.core.runtime.extensions import db
from app.core.runtime.toggles import get_feature_toggles
from app.models.smart.smart_suite import (
    OnlineQuiz,
    QuizAttempt,
    QuizQuestion,
    SessionAttempt,
    TestSession,
)


def is_global_sessions_enabled(school_id: int) -> bool:
    return bool(get_feature_toggles(school_id).get("enable_test_sessions", False))


def _group_session_questions(quiz: OnlineQuiz) -> dict:
    """Group already-loaded quiz.questions by session_id in memory (zero extra DB queries)."""
    sessions = list(quiz.sessions or [])
    first_sid = sessions[0].id if sessions else None
    grouped = {s.id: [] for s in sessions}
    for q in (quiz.questions or []):
        sid = q.session_id if (q.session_id and q.session_id in grouped) else first_sid
        if sid is not None:
            grouped.setdefault(sid, []).append(q)
    return grouped


def _session_marks_from_qs(sess: TestSession, qs: list) -> float:
    return round(sum(float(q.marks or sess.marks_per_question or 1.0) for q in qs), 2)


def quiz_has_active_sessions(quiz: OnlineQuiz, school_id: int, attempt: QuizAttempt | None = None, sas: list | None = None) -> bool:
    """
    True if this quiz should execute in multi-session mode.
    - Existing attempts that already have SessionAttempt rows ALWAYS keep their session structure
      even if global Test Sessions is later toggled OFF.
    - Otherwise active only when global toggle is ON, per-test enable_sessions is ON, and >= 1 session exists.
    """
    if sas is not None and len(sas) > 0:
        return True
    if attempt and attempt.id:
        existing_sa = SessionAttempt.query.filter_by(quiz_attempt_id=attempt.id).first()
        if existing_sa:
            return True
    if not quiz or not getattr(quiz, "enable_sessions", False):
        return False
    if not is_global_sessions_enabled(school_id):
        return False
    return len(list(quiz.sessions or [])) > 0


def validate_quiz_sessions_for_publish(quiz: OnlineQuiz):
    """
    Validate all sessions before publishing a session-enabled exam.
    Returns (ok: bool, blockers: list[str], summary: dict).
    """
    sessions = list(quiz.sessions or [])
    grouped = _group_session_questions(quiz)
    blockers = []
    total_q = 0
    total_marks = 0.0
    total_mins = 0
    per_session = []

    if not sessions:
        blockers.append("Add at least 1 session before publishing a session-enabled exam.")
    for s in sessions:
        qs = [q for q in (quiz.questions or []) if q.session_id == s.id]
        q_cnt = len(qs)
        s_marks = _session_marks_from_qs(s, qs)
        s_dur = int(s.duration_minutes or 0)
        total_q += q_cnt
        total_marks += s_marks
        total_mins += max(0, s_dur)
        warns = []
        if q_cnt == 0:
            warns.append("0 questions")
            blockers.append(f"Session '{s.name}' has 0 questions — add at least 1 question or delete the empty session.")
        if s_dur <= 0:
            warns.append("0 min duration")
            blockers.append(f"Session '{s.name}' has 0 minute duration — set a valid duration.")
        per_session.append({
            "id": s.id,
            "name": s.name,
            "order_index": s.order_index,
            "question_count": q_cnt,
            "marks": s_marks,
            "duration_minutes": s_dur,
            "warnings": warns,
        })

    unassigned = [q for q in (quiz.questions or []) if not q.session_id]
    if unassigned and sessions:
        per_session[0]["unassigned_count"] = len(unassigned)

    summary = {
        "session_count": len(sessions),
        "total_questions": total_q,
        "total_marks": round(total_marks, 2),
        "total_minutes": total_mins,
        "break_total_minutes": max(0, len(sessions) - 1) * int(getattr(quiz, "break_minutes", 0) or 0),
        "per_session": per_session,
        "unassigned_questions": len(unassigned),
    }
    return (len(blockers) == 0), blockers, summary


def ensure_session_attempts(quiz: OnlineQuiz, attempt: QuizAttempt, sas: list | None = None) -> list:
    """Ensure every TestSession of `quiz` has a matching SessionAttempt row for `attempt`."""
    sessions = list(quiz.sessions or [])
    if sas is None:
        sas = SessionAttempt.query.filter_by(quiz_attempt_id=attempt.id).all()
    existing = {sa.session_id: sa for sa in sas}
    grouped = _group_session_questions(quiz) if len(existing) < len(sessions) else None
    created = False
    ordered = []
    for s in sessions:
        sa = existing.get(s.id)
        if not sa:
            s_marks = _session_marks_from_qs(s, grouped.get(s.id, [])) if grouped is not None else s.total_marks
            sa = SessionAttempt(
                school_id=attempt.school_id,
                quiz_attempt_id=attempt.id,
                session_id=s.id,
                student_id=attempt.student_id,
                status="Not Started",
                max_score=s_marks,
            )
            db.session.add(sa)
            created = True
        ordered.append(sa)
    if created:
        db.session.flush()
    return ordered


def _session_questions(quiz: OnlineQuiz, session_id: int) -> list:
    sessions = list(quiz.sessions or [])
    first_sid = sessions[0].id if sessions else None
    return [q for q in (quiz.questions or []) if q.session_id == session_id or (q.session_id is None and session_id == first_sid)]


def session_remaining_seconds(quiz: OnlineQuiz, attempt: QuizAttempt, sa: SessionAttempt, sess: TestSession) -> int:
    """
    Server-authoritative remaining seconds for a session.
    - Locked mode: strictly derived from immutable deadline (started_at + duration) - server now.
      Refresh, re-login, or device change can ONLY decrease remaining time.
    - Free mode (per_session): tracks banked elapsed_seconds across pauses + live (now - last_resumed_at).
      Refreshing an active session NEVER resets last_resumed_at or adds time.
    - Free mode (total): derived from immutable attempt.ends_at - server now.
    """
    if sa.status in ("Submitted", "Auto-Submitted"):
        return 0
    now = datetime.utcnow()
    nav_mode = getattr(quiz, "session_nav_mode", "locked") or "locked"
    timer_mode = getattr(quiz, "session_timer_mode", "per_session") or "per_session"

    if nav_mode == "free" and timer_mode == "total":
        total_sec = sum(max(60, int((s.duration_minutes or 15) * 60)) for s in (quiz.sessions or []))
        if attempt.ends_at:
            return max(0, int((attempt.ends_at - now).total_seconds()))
        if attempt.started_at:
            return max(0, int(((attempt.started_at + timedelta(seconds=total_sec)) - now).total_seconds()))
        return total_sec

    dur_sec = max(60, int((sess.duration_minutes or 15) * 60))
    if sa.status == "Not Started" or not sa.started_at:
        return dur_sec

    if nav_mode == "locked":
        max_deadline = sa.started_at + timedelta(seconds=dur_sec)
        deadline = sa.ends_at if (sa.ends_at and sa.ends_at <= max_deadline) else max_deadline
        return max(0, int((deadline - now).total_seconds()))

    # Free mode (per_session)
    elapsed = int(sa.elapsed_seconds or 0)
    if sa.status == "In Progress" and sa.last_resumed_at:
        elapsed += max(0, int((now - sa.last_resumed_at).total_seconds()))
    return max(0, dur_sec - elapsed)


def get_active_break_remaining_seconds(attempt: QuizAttempt, sas: list | None = None) -> int:
    """Return remaining seconds of any active inter-session break countdown."""
    now = datetime.utcnow()
    if sas is None:
        sas = SessionAttempt.query.filter_by(quiz_attempt_id=attempt.id).all()
    max_rem = 0
    for sa in sas:
        if sa.break_ends_at and sa.break_ends_at > now:
            rem = int((sa.break_ends_at - now).total_seconds())
            if rem > max_rem:
                max_rem = rem
    return max_rem


def _pause_session(sa: SessionAttempt, now: datetime):
    """Pause an actively running session in Free mode, banking exact elapsed seconds."""
    if sa.status == "In Progress" and sa.last_resumed_at:
        delta = max(0, int((now - sa.last_resumed_at).total_seconds()))
        sa.elapsed_seconds = int(sa.elapsed_seconds or 0) + delta
        sa.last_resumed_at = None


def auto_submit_expired_sessions(quiz: OnlineQuiz, attempt: QuizAttempt, sas: list | None = None) -> bool:
    """Auto-submit any In Progress session whose server timer has expired. Returns True if any changed."""
    if not attempt or attempt.status != "In Progress":
        return False
    sessions = list(quiz.sessions or [])
    if not sessions:
        return False
    sas = ensure_session_attempts(quiz, attempt, sas=sas)
    sa_by_sid = {sa.session_id: sa for sa in sas}
    changed = False

    nav_mode = getattr(quiz, "session_nav_mode", "locked") or "locked"
    timer_mode = getattr(quiz, "session_timer_mode", "per_session") or "per_session"
    auto_sub_enabled = bool(getattr(quiz, "auto_submit_session", True))

    if nav_mode == "free" and timer_mode == "total":
        now = datetime.utcnow()
        if attempt.ends_at and now >= attempt.ends_at:
            for s in sessions:
                sa = sa_by_sid[s.id]
                if sa.status not in ("Submitted", "Auto-Submitted"):
                    submit_session_attempt(quiz, attempt, s.id, auto_submitted=True, auto_reason="Total exam timer expired", sas=sas)
                    changed = True
            return changed

    for s in sessions:
        sa = sa_by_sid[s.id]
        if sa.status == "In Progress" and (sa.last_resumed_at is not None or (nav_mode == "locked" and sa.started_at is not None)):
            rem = session_remaining_seconds(quiz, attempt, sa, s)
            if rem <= 0 and auto_sub_enabled:
                submit_session_attempt(
                    quiz,
                    attempt,
                    s.id,
                    auto_submitted=True,
                    auto_reason=f"Session '{s.name}' timer expired",
                    sas=sas,
                )
                changed = True
    return changed


def can_open_session(quiz: OnlineQuiz, attempt: QuizAttempt, target_session_id: int, sas: list | None = None):
    """Check if student is allowed to start/resume `target_session_id`."""
    sessions = list(quiz.sessions or [])
    sas = ensure_session_attempts(quiz, attempt, sas=sas)
    sa_by_sid = {sa.session_id: sa for sa in sas}
    target_sa = sa_by_sid.get(target_session_id)
    if not target_sa:
        return False, "Session not found."

    nav_mode = getattr(quiz, "session_nav_mode", "locked") or "locked"
    allow_return = bool(getattr(quiz, "allow_return_previous", False))

    if target_sa.status in ("Submitted", "Auto-Submitted"):
        return False, "This session has already been submitted and cannot be reopened."

    if nav_mode == "locked":
        for s in sessions:
            if s.id == target_session_id:
                break
            prev_sa = sa_by_sid[s.id]
            if prev_sa.status not in ("Submitted", "Auto-Submitted"):
                return False, f"Complete and submit '{s.name}' first to unlock this session."
    elif not allow_return:
        target_idx = next((i for i, s in enumerate(sessions) if s.id == target_session_id), 0)
        for i, s in enumerate(sessions):
            if i > target_idx and sa_by_sid[s.id].status != "Not Started":
                return False, "Returning to a previous session is disabled for this exam."

    return True, ""


def start_or_resume_session(quiz: OnlineQuiz, attempt: QuizAttempt, target_session_id: int, sas: list | None = None):
    """
    Start or resume a session server-side without EVER resetting or extending an active session's timer.
    """
    sas = ensure_session_attempts(quiz, attempt, sas=sas)
    auto_submit_expired_sessions(quiz, attempt, sas=sas)
    if attempt.status != "In Progress":
        return False, "This exam attempt has already been finalized.", None

    ok, err = can_open_session(quiz, attempt, target_session_id, sas=sas)
    if not ok:
        return False, err, None

    now = datetime.utcnow()
    target_sa = None
    sess_by_id = {s.id: s for s in (quiz.sessions or [])}
    nav_mode = getattr(quiz, "session_nav_mode", "locked") or "locked"

    for sa in sas:
        if sa.session_id == target_session_id:
            target_sa = sa
        elif nav_mode == "free" and sa.status == "In Progress" and sa.last_resumed_at is not None:
            _pause_session(sa, now)
        if sa.break_ends_at and sa.break_ends_at <= now:
            sa.break_ends_at = None

    sess = sess_by_id[target_session_id]
    dur_sec = max(60, int((sess.duration_minutes or 15) * 60))
    grouped = _group_session_questions(quiz)

    if target_sa.status == "Not Started" or not target_sa.started_at:
        # First-ever start of this session: anchor immutable started_at and ends_at
        target_sa.started_at = now
        target_sa.last_resumed_at = now
        target_sa.elapsed_seconds = 0
        target_sa.ends_at = now + timedelta(seconds=dur_sec)
        target_sa.status = "In Progress"
    elif target_sa.status == "In Progress":
        if nav_mode == "locked":
            # Immutable deadline in locked mode: NEVER reset started_at, last_resumed_at, or push ends_at forward
            max_deadline = target_sa.started_at + timedelta(seconds=dur_sec)
            if not target_sa.ends_at or target_sa.ends_at > max_deadline:
                target_sa.ends_at = max_deadline
            if not target_sa.last_resumed_at:
                target_sa.last_resumed_at = target_sa.started_at
        else:
            # Free mode: if ALREADY actively running (refresh/re-login), do NOT overwrite last_resumed_at!
            # Only set last_resumed_at when resuming from a paused state (last_resumed_at is None).
            if target_sa.last_resumed_at is None:
                rem_before = max(0, dur_sec - int(target_sa.elapsed_seconds or 0))
                target_sa.last_resumed_at = now
                target_sa.ends_at = now + timedelta(seconds=rem_before)

    rem_now = session_remaining_seconds(quiz, attempt, target_sa, sess)
    if rem_now <= 0 and bool(getattr(quiz, "auto_submit_session", True)):
        submit_session_attempt(
            quiz,
            attempt,
            sess.id,
            auto_submitted=True,
            auto_reason=f"Session '{sess.name}' timer expired",
            sas=sas,
        )
        db.session.flush()
        return False, f"Session '{sess.name}' timer has expired and was auto-submitted.", None

    target_sa.max_score = _session_marks_from_qs(sess, grouped.get(sess.id, []))
    db.session.flush()
    return True, "", target_sa


def score_and_finalize_parent_from_sessions(quiz: OnlineQuiz, attempt: QuizAttempt, auto_submitted=False, auto_reason="", sas: list | None = None):
    """Aggregate all SessionAttempt scores into the parent QuizAttempt and finalize it."""
    sas = ensure_session_attempts(quiz, attempt, sas=sas)
    total_score = round(sum(float(sa.score or 0.0) for sa in sas), 2)
    total_max = round(sum(float(sa.max_score or 0.0) for sa in sas), 2)
    total_correct = sum(int(sa.correct_count or 0) for sa in sas)
    total_wrong = sum(int(sa.wrong_count or 0) for sa in sas)
    total_unans = sum(int(sa.unanswered_count or 0) for sa in sas)
    total_elapsed = sum(int(sa.elapsed_seconds or 0) for sa in sas)
    pct = round((total_score / total_max) * 100.0, 1) if total_max else 0.0

    attempt.score = max(0.0, total_score)
    attempt.max_score = total_max
    attempt.percentage = pct
    attempt.correct_count = total_correct
    attempt.wrong_count = total_wrong
    attempt.unanswered_count = total_unans
    attempt.time_taken_seconds = max(1, total_elapsed)
    attempt.auto_submitted = bool(auto_submitted or all(sa.auto_submitted for sa in sas))
    attempt.auto_submit_reason = (auto_reason or (sas[-1].auto_submit_reason if sas else ""))[:120]
    attempt.status = "Auto-Submitted" if attempt.auto_submitted else "Submitted"
    attempt.submitted_at = datetime.utcnow()
    attempt.recalculate_trust_score()
    return attempt


def submit_session_attempt(
    quiz: OnlineQuiz,
    attempt: QuizAttempt,
    session_id: int,
    override_answers: dict | None = None,
    auto_submitted: bool = False,
    auto_reason: str = "",
    sas: list | None = None,
):
    """Score and finalize a single session; finalize the whole exam if all sessions are now submitted."""
    sas = ensure_session_attempts(quiz, attempt, sas=sas)
    sess = next((s for s in (quiz.sessions or []) if s.id == session_id), None)
    sa = next((x for x in sas if x.session_id == session_id), None)
    if not sess or not sa:
        return None, False

    now = datetime.utcnow()
    grouped = _group_session_questions(quiz)
    qs = grouped.get(session_id, [])
    qs_id_strs = {str(q.id) for q in qs}

    # Merge override answers into parent attempt answers_json ONLY for this session's questions
    # without ever dropping already-saved answers from other sessions
    merged = dict(attempt.answers_map)
    if isinstance(override_answers, dict):
        for k, v in override_answers.items():
            sk = str(k)
            if sk not in qs_id_strs:
                continue
            val = str(v or "").strip().upper()[:1]
            if val in ("A", "B", "C", "D"):
                merged[sk] = val
            elif v == "":
                merged.pop(sk, None)

    neg = float(sess.negative_marks if sess.negative_marks is not None else (quiz.negative_marking or 0.0))
    score = 0.0
    max_score = 0.0
    correct_c = 0
    wrong_c = 0
    unans_c = 0

    for q in qs:
        q_marks = float(q.marks or sess.marks_per_question or 1.0)
        max_score += q_marks
        ans = (merged.get(str(q.id)) or "").strip().upper()[:1]
        if ans in ("A", "B", "C", "D"):
            merged[str(q.id)] = ans
            if ans == (q.correct_option or "").strip().upper():
                score += q_marks
                correct_c += 1
            else:
                score -= neg
                wrong_c += 1
        else:
            unans_c += 1

    attempt.answers_json = json.dumps(merged)

    dur_sec = max(60, int((sess.duration_minutes or 15) * 60))
    nav_mode = getattr(quiz, "session_nav_mode", "locked") or "locked"
    if nav_mode == "locked" and sa.started_at:
        sa.elapsed_seconds = max(1, int((now - sa.started_at).total_seconds()))
    elif sa.status == "In Progress" and sa.last_resumed_at:
        sa.elapsed_seconds = int(sa.elapsed_seconds or 0) + max(0, int((now - sa.last_resumed_at).total_seconds()))
    elif not sa.started_at:
        sa.started_at = now
    sa.elapsed_seconds = min(max(1, int(sa.elapsed_seconds or 1)), dur_sec)
    sa.last_resumed_at = None
    sa.score = max(0.0, round(score, 2))
    sa.max_score = round(max_score, 2)
    sa.percentage = round((sa.score / sa.max_score) * 100.0, 1) if sa.max_score else 0.0
    sa.correct_count = correct_c
    sa.wrong_count = wrong_c
    sa.unanswered_count = unans_c
    sa.auto_submitted = bool(auto_submitted)
    sa.auto_submit_reason = (auto_reason or "")[:120]
    sa.status = "Auto-Submitted" if auto_submitted else "Submitted"
    sa.submitted_at = now

    all_done = all(x.status in ("Submitted", "Auto-Submitted") for x in sas)
    break_mins = int(getattr(quiz, "break_minutes", 0) or 0)
    if not all_done and break_mins > 0:
        sa.break_ends_at = now + timedelta(minutes=break_mins)
    else:
        sa.break_ends_at = None

    if all_done:
        score_and_finalize_parent_from_sessions(quiz, attempt, auto_submitted=auto_submitted, auto_reason=auto_reason, sas=sas)

    db.session.flush()
    return sa, all_done


def serialize_session_questions(quiz: OnlineQuiz, attempt: QuizAttempt, session_id: int) -> list:
    """Return questions for `session_id` with deterministic shuffled options (never leaks correct_option)."""
    from app.services.smart.quiz_service import ensure_attempt_orders
    q_order, opt_map = ensure_attempt_orders(quiz, attempt)
    qs = _group_session_questions(quiz).get(session_id, [])
    qs_ids = {q.id for q in qs}
    q_by_id = {q.id: q for q in qs}
    ordered_ids = [qid for qid in q_order if qid in qs_ids]
    for q in qs:
        if q.id not in ordered_ids:
            ordered_ids.append(q.id)

    labels = ["A", "B", "C", "D"]
    out = []
    for idx, qid in enumerate(ordered_ids, start=1):
        q = q_by_id[qid]
        orig_keys = opt_map.get(str(qid), ["A", "B", "C", "D"])
        options = [{"display": labels[i], "orig": orig, "text": q.option_text(orig)} for i, orig in enumerate(orig_keys)]
        out.append({
            "id": q.id,
            "session_id": session_id,
            "index": idx,
            "text": q.question_text,
            "marks": float(q.marks or 1.0),
            "options": options,
        })
    return out


def build_session_lobby_state(quiz: OnlineQuiz, attempt: QuizAttempt | None, sas: list | None = None) -> dict:
    """Build session list state for the student start/lobby screen and session switcher (zero N+1 queries)."""
    sessions = list(quiz.sessions or [])
    grouped = _group_session_questions(quiz)
    if attempt:
        sas = ensure_session_attempts(quiz, attempt, sas=sas)
    else:
        sas = []
    sa_by_sid = {sa.session_id: sa for sa in sas}
    ans_map = attempt.answers_map if attempt else {}

    rows = []
    active_session_id = None
    all_submitted = bool(attempt and sas and all(sa.status in ("Submitted", "Auto-Submitted") for sa in sas))

    for s in sessions:
        qs = grouped.get(s.id, [])
        answered = sum(1 for q in qs if (ans_map.get(str(q.id)) or "").strip().upper() in ("A", "B", "C", "D"))
        unanswered = len(qs) - answered
        sa = sa_by_sid.get(s.id)
        status = sa.status if sa else "Not Started"
        if sa and sa.status == "In Progress" and (sa.last_resumed_at is not None or sa.started_at is not None):
            active_session_id = s.id
        can_open = True
        lock_reason = ""
        if attempt and sa:
            can_open, lock_reason = can_open_session(quiz, attempt, s.id, sas=sas)
        elif not attempt:
            nav_mode = getattr(quiz, "session_nav_mode", "locked") or "locked"
            if nav_mode == "locked" and s.id != sessions[0].id:
                can_open = False
                lock_reason = f"Complete '{sessions[0].name}' first"
        rem_sec = session_remaining_seconds(quiz, attempt, sa, s) if (attempt and sa) else int((s.duration_minutes or 15) * 60)
        rows.append({
            "id": s.id,
            "name": s.name,
            "order_index": s.order_index,
            "question_count": len(qs),
            "marks": _session_marks_from_qs(s, qs),
            "duration_minutes": int(s.duration_minutes or 15),
            "negative_marks": float(s.negative_marks or 0.0),
            "passing_marks": s.passing_marks,
            "instructions": s.instructions or "",
            "status": status,
            "answered": answered,
            "unanswered": unanswered,
            "remaining_seconds": rem_sec,
            "can_open": can_open,
            "lock_reason": lock_reason,
            "is_active": (active_session_id == s.id),
        })

    break_rem = get_active_break_remaining_seconds(attempt, sas=sas) if attempt else 0
    return {
        "sessions": rows,
        "active_session_id": active_session_id,
        "nav_mode": getattr(quiz, "session_nav_mode", "locked") or "locked",
        "timer_mode": getattr(quiz, "session_timer_mode", "per_session") or "per_session",
        "allow_return_previous": bool(getattr(quiz, "allow_return_previous", False)),
        "break_minutes": int(getattr(quiz, "break_minutes", 0) or 0),
        "break_remaining_seconds": break_rem,
        "auto_submit_session": bool(getattr(quiz, "auto_submit_session", True)),
        "all_submitted": all_submitted,
    }


def _pct_to_grade(pct: float) -> str:
    if pct >= 90:
        return "A+"
    if pct >= 80:
        return "A"
    if pct >= 70:
        return "B+"
    if pct >= 60:
        return "B"
    if pct >= 50:
        return "C"
    if pct >= 40:
        return "D"
    return "F"


def build_session_result_breakdown(quiz: OnlineQuiz, attempt: QuizAttempt) -> dict | None:
    """Return session-wise result rows + grand total, grade, and rank if attempt has SessionAttempt rows."""
    sas = SessionAttempt.query.filter_by(quiz_attempt_id=attempt.id).order_by(SessionAttempt.id.asc()).all()
    if not sas:
        return None
    sess_by_id = {s.id: s for s in (quiz.sessions or [])}
    rows = []
    for sa in sas:
        s = sess_by_id.get(sa.session_id)
        name = s.name if s else f"Session #{sa.session_id}"
        passing_m = s.passing_marks if s else None
        passed = (float(sa.score or 0.0) >= float(passing_m)) if passing_m is not None else (float(sa.percentage or 0.0) >= float(quiz.passing_percentage or 40.0))
        rows.append({
            "session_id": sa.session_id,
            "name": name,
            "score": round(float(sa.score or 0.0), 2),
            "max_score": round(float(sa.max_score or 0.0), 2),
            "percentage": round(float(sa.percentage or 0.0), 1),
            "correct": int(sa.correct_count or 0),
            "wrong": int(sa.wrong_count or 0),
            "skipped": int(sa.unanswered_count or 0),
            "time_taken_seconds": int(sa.elapsed_seconds or 0),
            "passing_marks": passing_m,
            "passed": passed,
            "status": sa.status,
        })

    all_done = (
        QuizAttempt.query.filter(
            QuizAttempt.quiz_id == quiz.id,
            QuizAttempt.status.in_(("Submitted", "Auto-Submitted")),
        )
        .all()
    )
    best_by_student = {}
    for a in all_done:
        prev = best_by_student.get(a.student_id)
        if prev is None or float(a.score or 0.0) > float(prev.score or 0.0):
            best_by_student[a.student_id] = a
    ranked = sorted(best_by_student.values(), key=lambda x: (-float(x.score or 0.0), int(x.time_taken_seconds or 0)))
    rank = next((i for i, a in enumerate(ranked, start=1) if a.student_id == attempt.student_id), 1)

    return {
        "rows": rows,
        "total_score": round(float(attempt.score or 0.0), 2),
        "total_max": round(float(attempt.max_score or 0.0), 2),
        "percentage": round(float(attempt.percentage or 0.0), 1),
        "grade": _pct_to_grade(float(attempt.percentage or 0.0)),
        "rank": rank,
        "total_students_ranked": len(ranked),
    }


def build_session_analytics(quiz: OnlineQuiz) -> list:
    """Admin analytics per session: average score, avg %, pass rate, and hardest questions."""
    sessions = list(quiz.sessions or [])
    if not sessions:
        return []
    grouped = _group_session_questions(quiz)
    done_attempts = (
        QuizAttempt.query.filter(
            QuizAttempt.quiz_id == quiz.id,
            QuizAttempt.status.in_(("Submitted", "Auto-Submitted")),
        )
        .all()
    )
    att_ids = [a.id for a in done_attempts]
    sa_rows = SessionAttempt.query.filter(SessionAttempt.quiz_attempt_id.in_(att_ids)).all() if att_ids else []
    by_sid = {}
    for sa in sa_rows:
        by_sid.setdefault(sa.session_id, []).append(sa)

    out = []
    for s in sessions:
        s_sas = by_sid.get(s.id, [])
        avg_score = round(sum(float(x.score or 0.0) for x in s_sas) / len(s_sas), 2) if s_sas else 0.0
        avg_pct = round(sum(float(x.percentage or 0.0) for x in s_sas) / len(s_sas), 1) if s_sas else 0.0
        pass_cnt = 0
        for x in s_sas:
            if s.passing_marks is not None:
                if float(x.score or 0.0) >= float(s.passing_marks):
                    pass_cnt += 1
            elif float(x.percentage or 0.0) >= float(quiz.passing_percentage or 40.0):
                pass_cnt += 1
        pass_rate = round((pass_cnt / len(s_sas)) * 100.0, 1) if s_sas else 0.0

        qs = grouped.get(s.id, [])
        q_stats = []
        for q in qs:
            attempted_c = 0
            correct_c = 0
            for a in done_attempts:
                ans = (a.answers_map.get(str(q.id)) or "").strip().upper()
                if ans in ("A", "B", "C", "D"):
                    attempted_c += 1
                    if ans == (q.correct_option or "").strip().upper():
                        correct_c += 1
            acc = round((correct_c / attempted_c) * 100.0, 1) if attempted_c else None
            q_stats.append({
                "id": q.id,
                "text": (q.question_text or "")[:80],
                "attempted": attempted_c,
                "correct": correct_c,
                "accuracy": acc,
            })
        hardest = sorted([x for x in q_stats if x["accuracy"] is not None], key=lambda x: x["accuracy"])[:3]

        out.append({
            "id": s.id,
            "name": s.name,
            "attempts_count": len(s_sas),
            "question_count": len(qs),
            "max_score": _session_marks_from_qs(s, qs),
            "avg_score": avg_score,
            "avg_pct": avg_pct,
            "pass_rate": pass_rate,
            "hardest_questions": hardest,
        })
    return out
