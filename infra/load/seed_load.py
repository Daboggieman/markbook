"""Seed the load-test world through the REAL API (no SQL shortcuts).

Creates: one teacher (scores.enter, assigned scope), 150 students enrolled in
one class with one subject, one assessment with a CA1/CA2/Test/Exam template.
Prints the JSON the k6 script consumes (assessment id, component keys, token).

Usage (API on :8001, dev stack up):
    .venv/bin/python ../../infra/load/seed_load.py > ../../infra/load/world.json
"""

import json
import os
import sys
from uuid import uuid4

import httpx

BASE = "http://localhost:8001/api/v1"
ADMIN = ("admin@seed.school", "Dev-Admin-2026")


def main() -> int:
    c = httpx.Client(base_url=BASE, timeout=30)

    r = c.post("/auth/login", json={"email": ADMIN[0], "password": ADMIN[1]})
    r.raise_for_status()
    admin_token = r.json()["access_token"]
    h = {"Authorization": f"Bearer {admin_token}"}

    tag = uuid4().hex[:8]
    made: dict = {"tag": tag}

    # teacher
    r = c.post(
        "/auth/users",
        json={
            "email": f"load-{tag}@seed.school",
            "username": f"load_{tag}",
            "password": "Load-Teacher-2026",
        },
        headers=h,
    )
    r.raise_for_status()
    teacher = r.json()

    # role + grant: scores.enter, assigned scope
    r = c.post("/roles", json={"name": f"load-{tag}", "description": "load test"}, headers=h)
    r.raise_for_status()
    role = r.json()
    r = c.post(f"/roles/{role['id']}/permissions", json={"permission_codes": ["assessments.view"], "scope_type": "school"}, headers=h)
    r.raise_for_status()
    r = c.post(f"/roles/{role['id']}/permissions", json={"permission_codes": ["scores.enter"], "scope_type": "assigned"}, headers=h)
    r.raise_for_status()
    r = c.post(f"/users/{teacher['id']}/roles", json={"role_id": role["id"]}, headers=h)
    r.raise_for_status()

    # teacher token
    r = c.post(
        "/auth/login",
        json={"email": f"load-{tag}@seed.school", "password": "Load-Teacher-2026"},
    )
    r.raise_for_status()
    teacher_token = r.json()["access_token"]

    # academic world
    th = {"Authorization": f"Bearer {teacher_token}"}
    r = c.post("/academic-sessions", json={"name": f"2025/2026-load-{tag}", "is_current": True}, headers=h)
    r.raise_for_status()
    session_id = r.json()["id"]
    r = c.post("/terms", json={"session_id": session_id, "name": "First Term", "ordinal": 1}, headers=h)
    r.raise_for_status()
    term_id = r.json()["id"]

    level = c.get("/educational-levels", headers=h).json()[0]
    r = c.post("/classes", json={"level_id": level["id"], "name": f"Load {tag}"}, headers=h)
    r.raise_for_status()
    class_id = r.json()["id"]
    r = c.post("/sections", json={"class_id": class_id, "name": "A"}, headers=h)
    r.raise_for_status()
    section_id = r.json()["id"]
    r = c.post("/subjects", json={"name": f"Mathematics {tag}", "code": f"LOAD{tag}"}, headers=h)
    r.raise_for_status()
    subject_id = r.json()["id"]
    r = c.post("/class-subjects", json={"class_id": class_id, "subject_id": subject_id}, headers=h)
    r.raise_for_status()

    enrolments = []
    students = []
    count = int(os.environ.get("SEED_STUDENTS", "1500"))
    for i in range(count):
        r = c.post(
            "/students",
            json={
                "first_name": f"Load{i}",
                "last_name": f"Student {tag}",
                "admission_no": f"LOAD-{tag}-{i:04d}",
                "allow_duplicate": True,  # load scaffolding: unique admission numbers make real duplicates impossible
            },
            headers=h,
        )
        r.raise_for_status()
        student = r.json()
        students.append(student["id"])
        r = c.post(
            "/enrolments",
            json={"student_id": student["id"], "session_id": session_id, "class_id": class_id, "section_id": section_id},
            headers=h,
        )
        r.raise_for_status()
        enrolments.append(r.json())
    made["enrolment_ids"] = [e["id"] for e in enrolments]

    # teacher assignment
    r = c.post(
        "/teacher-assignments",
        json={"teacher_user_id": teacher["id"], "session_id": session_id, "class_id": class_id, "subject_id": subject_id, "role": "subject"},
        headers=h,
    )
    r.raise_for_status()

    # template + version + activate + assessment
    components = [
        {"key": "ca1", "label": "CA1", "max_score": 10, "weight": 10},
        {"key": "ca2", "label": "CA2", "max_score": 10, "weight": 10},
        {"key": "test", "label": "Test", "max_score": 20, "weight": 20},
        {"key": "exam", "label": "Exam", "max_score": 60, "weight": 60},
    ]
    r = c.post("/assessment-templates", json={"name": f"Load {tag}", "definition": {"components": components}}, headers=h)
    r.raise_for_status()
    template = r.json()
    r = c.post(f"/assessment-templates/{template['id']}/versions", json={"definition": {"components": components}}, headers=h)
    r.raise_for_status()
    version = r.json()
    r = c.post(f"/template-versions/{version['id']}/activate", headers=h)
    r.raise_for_status()
    r = c.post(
        "/assessments",
        json={"term_id": term_id, "class_id": class_id, "section_id": section_id, "subject_id": subject_id, "template_version_id": version["id"]},
        headers=h,
    )
    r.raise_for_status()
    made["assessment_id"] = r.json()["id"]

    # the sheet carries one row per student with the subject_enrolment id —
    # the upsert row key the load test writes against
    r = c.get(f"/assessments/{made['assessment_id']}/sheet", headers=th)
    r.raise_for_status()
    made["subject_enrolment_ids"] = [row["subject_enrolment_id"] for row in r.json()["rows"]]

    made["teacher_email"] = f"load-{tag}@seed.school"
    made["teacher_password"] = "Load-Teacher-2026"
    made["components"] = [c_["key"] for c_ in components]
    print(json.dumps(made, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
