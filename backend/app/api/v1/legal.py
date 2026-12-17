from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from typing import List
from backend.app.core.config import settings

router = APIRouter(prefix="/legal", tags=["legal"])


class LegalSection(BaseModel):
    heading: str
    content: str


class LegalDocument(BaseModel):
    id: str
    title: str
    version: str
    last_updated: str
    jurisdiction: str
    summary: str
    sections: List[LegalSection]


PRIVACY_POLICY = LegalDocument(
    id="privacy-policy",
    title="EDWISE Learning Analytics - Privacy Notice",
    version="4.3",
    last_updated="2026-12-01",
    jurisdiction="Demonstration project (not certified under any regulation)",
    summary=(
        "This notice describes what the EDWISE Learning Analytics Suite actually does with student academic "
        "records, attendance and teacher activity. EDWISE is a demonstration project: it has not been audited or "
        "certified under any privacy law or education regulation. A school that uses it with real student data "
        "remains responsible for its own legal review (for example under the laws that apply to it)."
    ),
    sections=[
        LegalSection(
            heading="1. Status and limits of this service",
            content=(
                "EDWISE was built as a student project. Nothing in this notice is a claim of compliance with FERPA, "
                "CBSE guidelines, the Digital Personal Data Protection Act or any similar rule. Traffic between your "
                "browser and the service uses HTTPS. Data is stored in a managed PostgreSQL database; whether it is "
                "encrypted at rest, and how, is determined by that database provider."
            ),
        ),
        LegalSection(
            heading="2. How students claim an account",
            content=(
                "A student account can only be created by someone who holds the student's admission number, class and "
                "the one-time claim code issued by the school office. A claim code works once. Every failed attempt "
                "receives the same message, so the form does not reveal which admission numbers exist, and repeated "
                "failed attempts are temporarily blocked."
            ),
        ),
        LegalSection(
            heading="3. Who can see what",
            content=(
                "Students can see only their own marks, attendance, assignments and feedback. Teachers can see students "
                "in the classes and sections they are assigned to, and the marks, attendance, assignments and doubts for "
                "the subjects they teach. Whole-student summaries (such as performance estimates and recommendations) "
                "are available to the teachers of that student's section and to administrators. Teachers do not see "
                "students' contact details. Administrators can see all records."
            ),
        ),
        LegalSection(
            heading="4. Machine learning and indicators",
            content=(
                "Performance estimates, risk indicators and what-if simulations are statistical aids computed from past "
                "attendance and assessment patterns. They are never an automated decision, and the models shown in this "
                "demonstration are trained on synthetic data, so their accuracy on real students is unknown. Risk "
                "indicators are shown to teachers and administrators, not to students. The what-if simulator gives "
                "students projected scores only."
            ),
        ),
        LegalSection(
            heading="5. Audit trail",
            content=(
                "Changes to marks, attendance, enrollments, user accounts, teacher assignments and the export of reports "
                "are recorded with the acting user, the time, the before and after values and a reason where one is "
                "required. The log is append-only inside the application. It is not cryptographically sealed, so a person "
                "with direct database access could still alter it."
            ),
        ),
        LegalSection(
            heading="6. Sessions and security",
            content=(
                "Signing in creates a session that ends when the browser is closed, at the latest after 14 days. Signing "
                "out, changing a password or an administrator resetting a password ends all sessions of that account on "
                "every device. Passwords are stored only as salted bcrypt hashes."
            ),
        ),
        LegalSection(
            heading="7. Third-party services and data sharing",
            content=(
                "The service runs on third-party hosting providers (a web host, a database host and a content network). "
                "The sign-in pages load fonts from Google Fonts, which means your browser contacts Google when you open "
                "them. Student data is not sold, used for advertising, or shared with advertisers."
            ),
        ),
        LegalSection(
            heading="8. Student and guardian requests",
            content=(
                "Enrolled students and guardians can ask the school office to show their records and to correct "
                "clerical errors. Corrections are made by the school's administrators."
            ),
        ),
    ],
)

TERMS_OF_SERVICE = LegalDocument(
    id="terms-of-service",
    title="EDWISE Learning Analytics - Terms of Use",
    version="4.3",
    last_updated="2026-12-01",
    jurisdiction="Institutional academic governance and code of conduct",
    summary=(
        "These terms cover authorised access, honest record keeping and acceptable use of the platform by "
        "teachers, administrators and students."
    ),
    sections=[
        LegalSection(
            heading="1. Authorised access",
            content=(
                "Access is for people the institution has enrolled or employed and who have a legitimate educational "
                "need. Sharing credentials, trying to read other people's records, or automated scraping is not allowed."
            ),
        ),
        LegalSection(
            heading="2. Honest records",
            content=(
                "Teachers and administrators agree to record marks and attendance accurately and in good faith. "
                "Falsifying records or manipulating scores is a breach of these terms and will be investigated using "
                "the audit trail."
            ),
        ),
        LegalSection(
            heading="3. Account security",
            content=(
                "Keep your password private and choose your own as soon as you are asked to. Tell an administrator "
                "straight away if you think someone else has used your account. Sessions end when the browser is closed "
                "and after at most 14 days; use Sign out on shared computers."
            ),
        ),
        LegalSection(
            heading="4. Teacher judgement over indicators",
            content=(
                "Teachers keep full pedagogical discretion. Estimates, risk indicators and lesson-plan suggestions are "
                "advisory prompts for early support and must not be used as the sole basis for any decision about a student."
            ),
        ),
        LegalSection(
            heading="5. Changes to marks",
            content=(
                "Changing an existing mark requires a written reason. Changes to marks, attendance and other records "
                "are always logged for administrators to review."
            ),
        ),
        LegalSection(
            heading="6. Acceptable use",
            content=(
                "Do not probe or test the security of the system, or try to bypass authentication. Keep the doubt "
                "forum and the notice board respectful and free of abusive language."
            ),
        ),
        LegalSection(
            heading="7. Suspension",
            content=(
                "The institution may suspend or end access for anyone who breaks these terms or its code of conduct."
            ),
        ),
    ],
)


def public_document(demo):
    if not settings.school_mode:
        return demo
    return LegalDocument(
        id=demo.id, title=f"{settings.SCHOOL_NAME} — {demo.title.split(' - ')[-1]}",
        jurisdiction="See school policy", version="School edition", last_updated="See published policy",
        summary="Access is limited to authorised school users. Use records only for assigned school duties.",
        sections=[
            LegalSection(heading="Educational records", content=(
                "The school manages rosters, attendance, assessments, submissions, staff activity and audit records. "
                "Model predictions are disabled in this deployment."
            )),
            LegalSection(heading="School policy", content=(
                "For authorised uses, service providers, retention periods, rights and support procedures see "
                f"{settings.PRIVACY_NOTICE_URL}"
            )),
            LegalSection(heading="Access, correction and incident reporting",
                         content=f"Contact the school at {settings.PRIVACY_CONTACT}."),
        ],
    )


@router.get("/privacy", response_model=LegalDocument)
def get_privacy_policy():
    """Retrieve the official EDWISE Institutional Privacy Policy (Publicly Accessible)."""
    return public_document(PRIVACY_POLICY)


@router.get("/privacy-policy", response_model=LegalDocument)
def get_privacy_policy_alias():
    """Alias for privacy policy."""
    return public_document(PRIVACY_POLICY)


@router.get("/terms", response_model=LegalDocument)
def get_terms_of_service():
    """Retrieve the official EDWISE Institutional Terms of Service (Publicly Accessible)."""
    return public_document(TERMS_OF_SERVICE)


@router.get("/terms-of-service", response_model=LegalDocument)
def get_terms_of_service_alias():
    """Alias for terms of service."""
    return public_document(TERMS_OF_SERVICE)


@router.get("/{doc_type}", response_model=LegalDocument)
def get_legal_document(doc_type: str):
    """Retrieve legal document by type ('privacy' or 'terms')."""
    clean = doc_type.lower().strip()
    if clean in ("privacy", "privacy-policy", "privacy_policy"):
        return public_document(PRIVACY_POLICY)
    elif clean in ("terms", "terms-of-service", "terms_of_service", "tos"):
        return public_document(TERMS_OF_SERVICE)
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"Legal document '{doc_type}' not found. Supported: 'privacy', 'terms'.",
    )
