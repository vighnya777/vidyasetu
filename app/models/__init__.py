from app.models.identity.core import (
    TimestampMixin,
    School,
    Role,
    Permission,
    RolePermission,
    User,
    Setting,
    AuditLog,
    OtpCode,
    ProfileAuditLog,
    AuthRateLimit,
)
from app.models.academic.academics import (
    AcademicYear,
    SchoolClass,
    Section,
    Subject,
    ClassSubject,
    Parent,
    Student,
    StudentParent,
    Document,
)
from app.models.academic.admissions import (
    Enquiry,
    Admission,
    CareerApplication,
    AlumniRegistration,
)
from app.models.academic.attendance import (
    AttendanceStudent,
    AttendanceStaff,
    LeaveRequest,
)
from app.models.campus.finance import (
    FeeStructure,
    FeeInstallment,
    Invoice,
    Payment,
    Receipt,
    Discount,
    Expense,
    Payroll,
    UPIPaymentOrder,
)
from app.models.academic.exams import (
    Exam,
    Mark,
    ReportCard,
    Homework,
    TimetableSlot,
)
from app.models.campus.communication import (
    Notice,
    InAppNotification,
    MessageTemplate,
    MessageLog,
    PtmSlot,
    PtmBooking,
)
from app.models.campus.operations import (
    Staff,
    Route,
    Vehicle,
    TransportAssignment,
    Book,
    BookIssue, BookReservation,
    HostelRoom,
    HostelAllocation,
    Visitor,
    GatePass,
    MedicalRecord,
    DisciplineRecord,
    House,
    Event,
    InventoryItem,
    Asset,
    Certificate,
    CmsPage,
)
from app.models.smart.smart_suite import (
    AttendanceScanLog,
    OnlineQuiz,
    QuizQuestion,
    QuizAttempt,
    QuizAttemptGrant,
    QuizAdminAuditLog,
    StudyMaterial,
    HomeworkSubmission,
    CertificateRequest,
    TransportTripAlert,
    ActivityFee,
)
from app.models.results import (
    ResultAuditLog,
    ResultSession,
    ResultSubject,
    StudentResultRecord,
    StudentSubjectMark,
)
