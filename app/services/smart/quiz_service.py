import json
import random
from datetime import datetime, timedelta
from app.core.runtime.extensions import db
from app.models import (
    OnlineQuiz,
    QuizAdminAuditLog,
    QuizAttempt,
    QuizAttemptGrant,
)

COUNTED_VIOLATION_TYPES = {
    "tab_switch",
    "window_blur",
    "fullscreen_exit",
    "copy_attempt",
    "cut_attempt",
    "paste_attempt",
    "right_click",
    "devtools_shortcut",
    "print_screen",
    "view_source",
    "refresh_shortcut",
    "back_navigation",
    "webcam_lost",
    "camera_covered",
}


def parse_user_agent_device(ua: str) -> str:
    """Parse a User-Agent string into a concise, human-readable Browser on OS/Device label."""
    s = (ua or "").strip()
    if not s:
        return ""
    low = s.lower()

    # Detect browser
    if "edg/" in low or "edga/" in low or "edgios/" in low or "edge/" in low:
        browser = "Edge"
    elif "opr/" in low or "opera" in low:
        browser = "Opera"
    elif "samsungbrowser/" in low:
        browser = "Samsung Internet"
    elif "firefox/" in low or "fxios/" in low:
        browser = "Firefox"
    elif "chrome/" in low or "crios/" in low:
        browser = "Chrome"
    elif "safari/" in low:
        browser = "Safari"
    else:
        browser = "Browser"

    # Detect OS / Device
    if "iphone" in low:
        os_name = "iPhone"
    elif "ipad" in low:
        os_name = "iPad"
    elif "android" in low:
        os_name = "Android"
    elif "windows" in low:
        os_name = "Windows"
    elif "macintosh" in low or "mac os x" in low:
        os_name = "macOS"
    elif "cros" in low:
        os_name = "ChromeOS"
    elif "linux" in low:
        os_name = "Linux"
    else:
        os_name = ""

    if os_name:
        return f"{browser} on {os_name}"
    if browser != "Browser":
        return browser
    return s[:60]


def effective_max_warnings(quiz: OnlineQuiz) -> int:
    mw = int(getattr(quiz, "max_warnings", 5) or 5)
    return 5 if mw <= 0 else mw


def server_remaining_seconds(quiz: OnlineQuiz, attempt: QuizAttempt) -> int:
    duration_sec = int((quiz.duration_minutes or 20) * 60)
    if not attempt:
        return duration_sec
    now = datetime.utcnow()
    if attempt.ends_at:
        return max(0, int((attempt.ends_at - now).total_seconds()))
    if attempt.started_at:
        deadline = attempt.started_at + timedelta(seconds=duration_sec)
        return max(0, int((deadline - now).total_seconds()))
    return duration_sec


def ensure_attempt_orders(quiz: OnlineQuiz, attempt: QuizAttempt):
    """Persist per-attempt question order and option order server-side once."""
    questions = list(quiz.questions)
    q_by_id = {q.id: q for q in questions}

    q_order = [qid for qid in attempt.question_order_list if qid in q_by_id]
    if len(q_order) != len(questions):
        q_order = [q.id for q in questions]
        if quiz.shuffle_questions:
            rng = random.Random(f"qord-{quiz.id}-{attempt.student_id}-{attempt.attempt_number or 1}-{attempt.id or 0}")
            rng.shuffle(q_order)
        attempt.question_order_json = json.dumps(q_order)

    opt_map = attempt.option_order_map
    changed_opts = False
    for qid in q_order:
        key = str(qid)
        if key not in opt_map or not isinstance(opt_map[key], list) or len(opt_map[key]) != 4:
            orig_keys = ["A", "B", "C", "D"]
            if getattr(quiz, "shuffle_options", True):
                rng = random.Random(f"opt-{quiz.id}-{attempt.student_id}-{attempt.attempt_number or 1}-{qid}")
                rng.shuffle(orig_keys)
            opt_map[key] = orig_keys
            changed_opts = True
    if changed_opts:
        attempt.option_order_json = json.dumps(opt_map)

    return q_order, opt_map


def serialize_attempt_questions(quiz: OnlineQuiz, attempt: QuizAttempt) -> list:
    """Return questions & shuffled options for an active attempt (NEVER includes correct_option/explanation)."""
    q_order, opt_map = ensure_attempt_orders(quiz, attempt)
    q_by_id = {q.id: q for q in quiz.questions}
    labels = ["A", "B", "C", "D"]
    out = []
    for idx, qid in enumerate(q_order, start=1):
        q = q_by_id.get(qid)
        if not q:
            continue
        orig_keys = opt_map.get(str(qid), ["A", "B", "C", "D"])
        options = []
        for i, orig in enumerate(orig_keys):
            options.append({
                "display": labels[i],
                "orig": orig,
                "text": q.option_text(orig),
            })
        out.append({
            "id": q.id,
            "index": idx,
            "text": q.question_text,
            "marks": float(q.marks or 1.0),
            "options": options,
        })
    return out


def record_proctor_event(attempt: QuizAttempt, ev_type: str, detail: str, count_as_violation: bool = True):
    """Record a proctor event; ONLY verified violations reduce trust score."""
    ev_clean = (ev_type or "unknown").strip()[:40]
    is_violation = bool(count_as_violation and ev_clean in COUNTED_VIOLATION_TYPES)
    if is_violation:
        attempt.violation_count = int(attempt.violation_count or 0) + 1
        if ev_clean in ("tab_switch", "window_blur"):
            attempt.tab_switches = int(attempt.tab_switches or 0) + 1
        elif ev_clean in ("fullscreen_exit", "split_screen"):
            attempt.fullscreen_exits = int(attempt.fullscreen_exits or 0) + 1
        elif ev_clean in ("copy_attempt", "cut_attempt", "paste_attempt", "right_click"):
            attempt.copy_attempts = int(attempt.copy_attempts or 0) + 1
        elif ev_clean in ("devtools_shortcut", "print_screen", "view_source", "refresh_shortcut", "back_navigation"):
            attempt.devtools_attempts = int(attempt.devtools_attempts or 0) + 1
        attempt.flagged_for_cheating = True

    attempt.recalculate_trust_score()
    logs = attempt.violation_logs
    logs.append({
        "type": ev_clean,
        "detail": (detail or ev_clean)[:160],
        "at": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC"),
        "counted": is_violation,
        "warning_no": int(attempt.violation_count or 0) if is_violation else None,
        "trust_after": int(attempt.trust_score or 0),
    })
    attempt.violation_log_json = json.dumps(logs[-120:])


def score_and_finalize_attempt(
    quiz: OnlineQuiz,
    attempt: QuizAttempt,
    override_answers: dict | None = None,
    auto_submitted: bool = False,
    auto_reason: str = "",
) -> QuizAttempt:
    """Authoritatively score and finalize a QuizAttempt using server-saved answers (+ optional submitted form)."""
    saved = attempt.answers_map
    merged = dict(saved)
    if isinstance(override_answers, dict):
        for k, v in override_answers.items():
            val = str(v or "").strip().upper()[:1]
            if val in ("A", "B", "C", "D"):
                merged[str(k)] = val
            elif v == "":
                merged.pop(str(k), None)

    score = 0.0
    max_score = 0.0
    correct_count = 0
    wrong_count = 0
    unanswered_count = 0
    final_answers = {}
    neg = float(quiz.negative_marking or 0.0)

    for q in quiz.questions:
        max_score += float(q.marks or 1.0)
        ans = (merged.get(str(q.id)) or "").strip().upper()[:1]
        if ans in ("A", "B", "C", "D"):
            final_answers[str(q.id)] = ans
            if ans == q.correct_option:
                score += float(q.marks or 1.0)
                correct_count += 1
            else:
                score -= neg
                wrong_count += 1
        else:
            final_answers[str(q.id)] = ""
            unanswered_count += 1

    score = max(0.0, round(score, 2))
    max_score = round(max_score, 2)
    pct = round((score / max_score) * 100.0, 1) if max_score else 0.0

    now = datetime.utcnow()
    duration_sec = int((quiz.duration_minutes or 20) * 60)
    if attempt.started_at:
        elapsed = max(1, int((now - attempt.started_at).total_seconds()))
        if attempt.ends_at:
            max_allowed = max(duration_sec, int((attempt.ends_at - attempt.started_at).total_seconds()))
            elapsed = min(elapsed, max_allowed)
    else:
        elapsed = 0

    attempt.score = score
    attempt.max_score = max_score
    attempt.percentage = pct
    attempt.correct_count = correct_count
    attempt.wrong_count = wrong_count
    attempt.unanswered_count = unanswered_count
    attempt.answers_json = json.dumps(final_answers)
    attempt.time_taken_seconds = elapsed
    attempt.auto_submitted = bool(auto_submitted)
    attempt.auto_submit_reason = (auto_reason or "")[:120]
    attempt.status = "Auto-Submitted" if auto_submitted else "Submitted"
    attempt.submitted_at = now
    attempt.recalculate_trust_score()
    return attempt


def auto_submit_if_expired(quiz: OnlineQuiz, attempt: QuizAttempt | None) -> bool:
    """If an In Progress attempt has passed its server ends_at deadline, auto-submit it immediately."""
    if not attempt or attempt.status != "In Progress":
        return False
    rem = server_remaining_seconds(quiz, attempt)
    if rem <= 0:
        score_and_finalize_attempt(
            quiz,
            attempt,
            override_answers=None,
            auto_submitted=True,
            auto_reason="Server exam timer expired",
        )
        db.session.commit()
        return True
    return False


def get_active_grant(school_id: int, quiz_id: int, student_id: int) -> QuizAttemptGrant | None:
    return (
        QuizAttemptGrant.query.filter_by(
            school_id=school_id,
            quiz_id=quiz_id,
            student_id=student_id,
            is_consumed=False,
        )
        .order_by(QuizAttemptGrant.id.desc())
        .first()
    )


def get_effective_attempt(school_id: int, quiz_id: int, student_id: int) -> QuizAttempt | None:
    """Return the official counted finished attempt for a student on a quiz (respects best vs latest rule)."""
    finished = (
        QuizAttempt.query.filter(
            QuizAttempt.school_id == school_id,
            QuizAttempt.quiz_id == quiz_id,
            QuizAttempt.student_id == student_id,
            QuizAttempt.status.in_(["Submitted", "Auto-Submitted", "Superseded"]),
        )
        .order_by(QuizAttempt.id.desc())
        .all()
    )
    if not finished:
        return None
    latest = finished[0]
    rule = (latest.counting_rule or "best").lower()
    if rule == "latest":
        return latest
    # Best score among non-archived attempts
    return max(finished, key=lambda a: (float(a.score or 0.0), a.id))


def log_quiz_admin_action(
    school_id: int,
    quiz_id: int,
    admin_user_id: int | None,
    action: str,
    reason: str,
    student_id: int | None = None,
    attempt_id: int | None = None,
    details: str = "",
):
    entry = QuizAdminAuditLog(
        school_id=school_id,
        quiz_id=quiz_id,
        student_id=student_id,
        attempt_id=attempt_id,
        admin_user_id=admin_user_id,
        action=action[:40],
        reason=(reason or "").strip()[:300],
        details=(details or "")[:1000],
    )
    db.session.add(entry)
    return entry
