"""
Teacher visibility rules, in one place.

A teacher's authority comes from ClassSubjectTeacher rows: (session, class, section or None, subject).
A row with section=None covers every section of that class. Everything a teacher may see is derived
from those rows through the methods below, so changing the policy means changing this file only.

Policy implemented (default):
  * subject-level data (marks, attendance, doubts, per-subject analytics) -> only the teacher's own
    subjects, only in the sections they teach;
  * whole-student views (estimates, recommendations, badges, student report) -> students in a
    class/section the teacher teaches (any subject), evaluated for the student's session;
  * class-wide views (class report, declining list, lesson plan) -> restricted to the teacher's
    sections and, where output is per-subject, to the teacher's subjects.

Standard library only so it can be unit-tested without the web stack.
"""
from dataclasses import dataclass
from typing import Iterable, Optional, Set, Tuple

# (class_id, subject_id, section_id or None)
Entry = Tuple[int, int, Optional[int]]


@dataclass(frozen=True)
class TeacherScope:
    unrestricted: bool = False          # administrators
    entries: Tuple[Entry, ...] = ()

    @classmethod
    def admin(cls) -> "TeacherScope":
        return cls(unrestricted=True)

    @classmethod
    def from_rows(cls, rows: Iterable[Entry]) -> "TeacherScope":
        return cls(unrestricted=False, entries=tuple(rows))

    # -- primitive: does an entry apply to a student in (class, section)? ------------------------
    @staticmethod
    def _applies(entry: Entry, class_id: Optional[int], section_id: Optional[int]) -> bool:
        e_class, _e_subject, e_section = entry
        if e_class != class_id:
            return False
        if e_section is None:            # class-wide assignment
            return True
        return section_id is not None and e_section == section_id

    # -- whole-student questions ------------------------------------------------------------------
    def covers_student(self, class_id: Optional[int], section_id: Optional[int]) -> bool:
        """Teaches at least one subject to a student in this class/section."""
        if self.unrestricted:
            return True
        return any(self._applies(e, class_id, section_id) for e in self.entries)

    def subjects_for_student(self, class_id: Optional[int], section_id: Optional[int]) -> Optional[Set[int]]:
        """Subjects this teacher teaches to a student in this class/section. None = every subject."""
        if self.unrestricted:
            return None
        return {e[1] for e in self.entries if self._applies(e, class_id, section_id)}

    def covers_subject_for_student(self, class_id, section_id, subject_id) -> bool:
        subjects = self.subjects_for_student(class_id, section_id)
        return True if subjects is None else subject_id in subjects

    # -- class-level questions ---------------------------------------------------------------------
    def covers_class(self, class_id: int) -> bool:
        return self.unrestricted or any(e[0] == class_id for e in self.entries)

    def sections_for_class(self, class_id: int) -> Optional[Set[int]]:
        """
        Sections of the class the teacher teaches. None = all sections (admin, or a class-wide
        assignment). An empty set = none. Section-less students are only covered by class-wide rows.
        """
        if self.unrestricted:
            return None
        rows = [e for e in self.entries if e[0] == class_id]
        if any(e[2] is None for e in rows):
            return None
        return {e[2] for e in rows}

    def subjects_for_class(self, class_id: int) -> Optional[Set[int]]:
        """Union of the teacher's subjects in the class (any section). None = every subject."""
        if self.unrestricted:
            return None
        return {e[1] for e in self.entries if e[0] == class_id}

    def class_ids(self) -> Optional[Set[int]]:
        if self.unrestricted:
            return None
        return {e[0] for e in self.entries}

    # -- helpers for filtering result sets -----------------------------------------------------------
    def allows_student_in_class(self, class_id, section_id) -> bool:
        """Is a student sitting in (class, section) inside the teacher's sections?"""
        sections = None if self.unrestricted else self.sections_for_class(class_id)
        if self.unrestricted:
            return True
        if not self.covers_class(class_id):
            return False
        if sections is None:
            return True
        return section_id is not None and section_id in sections
