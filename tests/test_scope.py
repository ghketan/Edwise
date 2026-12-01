"""Pure-Python tests for core/scope.py: python -m pytest tests/test_scope.py"""
import importlib.util
import pathlib
import sys

_p = pathlib.Path(__file__).resolve().parents[1] / "backend" / "app" / "core" / "scope.py"
_spec = importlib.util.spec_from_file_location("scope", _p)
scope = importlib.util.module_from_spec(_spec)
sys.modules["scope"] = scope
_spec.loader.exec_module(scope)
S = scope.TeacherScope

# Class 10: this teacher teaches Math (id 1) to section A (id 11) only, and Science (id 2) class-wide.
# Class 9: Math to section B (id 92) only.
T = S.from_rows([(10, 1, 11), (10, 2, None), (9, 1, 92)])


def test_whole_student_visibility_is_section_aware():
    assert T.covers_student(10, 11)        # section A: teaches Math there and Science class-wide
    assert T.covers_student(10, 12)        # section B: only via the class-wide Science row
    assert T.covers_student(10, None)      # unsectioned student: class-wide row covers
    assert T.covers_student(9, 92)
    assert not T.covers_student(9, 91)     # other section of class 9
    assert not T.covers_student(9, None)   # unsectioned student is NOT covered by a section-only row
    assert not T.covers_student(8, 1)      # class never taught


def test_subject_filtering_per_student():
    assert T.subjects_for_student(10, 11) == {1, 2}
    assert T.subjects_for_student(10, 12) == {2}
    assert T.subjects_for_student(9, 92) == {1}
    assert T.subjects_for_student(9, 91) == set()
    assert T.covers_subject_for_student(10, 12, 2) and not T.covers_subject_for_student(10, 12, 1)


def test_class_level_helpers():
    assert T.sections_for_class(10) is None                 # class-wide row => all sections
    assert T.sections_for_class(9) == {92}
    assert T.sections_for_class(8) == set()
    assert T.subjects_for_class(10) == {1, 2} and T.subjects_for_class(9) == {1}
    assert T.class_ids() == {9, 10}
    assert T.allows_student_in_class(9, 92) and not T.allows_student_in_class(9, 91)
    assert not T.allows_student_in_class(9, None) and T.allows_student_in_class(10, None)


def test_section_only_teacher_never_sees_unsectioned_students():
    only_a = S.from_rows([(5, 3, 51)])
    assert only_a.covers_student(5, 51)
    assert not only_a.covers_student(5, None)
    assert only_a.sections_for_class(5) == {51}
    assert not only_a.allows_student_in_class(5, None)


def test_admin_is_unrestricted_and_empty_teacher_sees_nothing():
    a = S.admin()
    assert a.covers_student(1, None) and a.subjects_for_student(1, 1) is None
    assert a.sections_for_class(3) is None and a.class_ids() is None and a.allows_student_in_class(7, None)
    none = S.from_rows([])
    assert not none.covers_student(1, 1) and none.subjects_for_student(1, 1) == set()
    assert none.sections_for_class(1) == set() and not none.covers_class(1)
