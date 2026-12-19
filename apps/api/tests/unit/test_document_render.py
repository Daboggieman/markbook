"""Document HTML rendering tests — escaping of user-supplied names.

Names (school, student, subject, term) and assessment labels are user data;
an ampersand, '<' or quote would break the generated HTML/PDF. This pins the
escaping added in the Phase 8 review.
"""

from app.documents.render import _esc, render_result_document_html


def test_escapes_special_characters() -> None:
    html = render_result_document_html(
        kind="report_card",
        school_name='St. Mary & Sons "Academy"',
        student_name="O'Neil <Q>",
        subject_name="Math & Science",
        term_name="First <Term>",
        rows=[
            {
                "assessment_label": "Mid-term & Exam",
                "total": "70",
                "grade": "B",
                "position": 1,
                "flags": [],
            }
        ],
    )
    assert "St. Mary &amp; Sons" in html
    assert "O&#x27;Neil &lt;Q&gt;" in html
    assert "Math &amp; Science" in html
    assert "First &lt;Term&gt;" in html
    assert "Mid-term &amp; Exam" in html
    # No raw angle brackets or bare ampersands survive into the markup.
    assert "& <" not in html
    assert "<Term>" not in html


def test_esc_transcript_variant() -> None:
    html = render_result_document_html(
        kind="transcript",
        school_name="A & B",
        student_name="<script>alert(1)</script>",
        subject_name="X",
        term_name="Term 1",
        rows=[
            {
                "assessment_label": "T1",
                "total": None,
                "grade": None,
                "position": None,
                "flags": ["flag_incomplete"],
            }
        ],
    )
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "flag_incomplete" in html  # flags are engine constants, not user data
    assert "<tr><td>T1</td><td>—</td><td>—</td><td>—</td>" in html


def test_esc_none_grade_and_label() -> None:
    html = render_result_document_html(
        kind="report_card",
        school_name="",
        student_name="",
        subject_name="",
        term_name="",
        rows=[{"assessment_label": None, "total": None, "grade": "A", "position": 3, "flags": []}],
    )
    assert "<tr><td></td><td>—</td><td>A</td><td>3</td>" in html
    assert _esc(None) == ""
