/**
 * Student detail (round-1 S4): the full record behind the roster link, plus
 * the per-student document store (S3) — a passport photo and PDF/image
 * documents, each with a time-limited download URL, uploaded from the browser.
 *
 * Gate matrix mirrors the backend: detail + document listing need
 * `students.view_details`; upload / delete / unarchive need `students.edit`.
 */
import type { components } from "@markbook/api-client";
import { useState, type FormEvent } from "react";
import { Link, Navigate, useParams } from "react-router";

import { api, newIdempotencyKey } from "../api/client";
import { problemMessage } from "../api/problem";
import { hasPermission, useAuth } from "../auth/AuthContext";
import {
  DataTable,
  Empty,
  ErrorBanner,
  Field,
  Loading,
  Panel,
} from "../components/ui";
import { useApiQuery, unwrap, type QueryState } from "../hooks/useApiQuery";
import { fmtDate } from "../lib/date";

type Student = components["schemas"]["StudentResponse"];
type StudentDocument = components["schemas"]["StudentDocumentItem"];
type DocumentUploadBody = components["schemas"]["Body_upload_student_document_api_v1_students__student_id__documents_post"];

const kindLabel = (kind: string): string =>
  kind === "passport" ? "Passport" : kind === "document" ? "Document" : kind;

function humanSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function DocumentsPanel({
  studentId,
  canEdit,
  q,
}: {
  studentId: string;
  canEdit: boolean;
  /** Shared with the detail header so the passport shows top-right (A1). */
  q: QueryState<StudentDocument[]>;
}) {
  const [busy, setBusy] = useState(false);
  const [rowError, setRowError] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const upload = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    setBusy(true);
    setUploadError(null);
    setDone(null);
    const form = e.currentTarget;
    const fileInput = form.querySelector<HTMLInputElement>('input[name="file"]');
    const file = fileInput?.files?.[0];
    if (!file) {
      setUploadError("Choose a file first.");
      setBusy(false);
      return;
    }
    try {
      const data = new FormData(form);
      await unwrap(
        api.POST("/api/v1/students/{student_id}/documents", {
          params: {
            header: { "Idempotency-Key": newIdempotencyKey() },
            path: { student_id: studentId },
          },
          // openapi-fetch sends a FormData body unchanged (multipart form-data).
          body: data as unknown as DocumentUploadBody,
        }),
      );
      form.reset();
      fileInput.value = "";
      setDone(`Uploaded ${file.name}`);
      q.reload();
    } catch (err) {
      setUploadError(problemMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Panel title="Student documents">
      {q.loading && <Loading />}
      {q.error && <ErrorBanner message={q.error} />}
      {q.data && q.data.length === 0 && (
        <Empty label="No documents yet." />
      )}
      {q.data && q.data.length > 0 && (
        <DataTable
          headers={["File", "Kind", "Description", "Size", "Added", "Download", ""]}
        >
          {q.data.map((d: StudentDocument) => (
            <tr key={d.id}>
              <td>{d.file_name}</td>
              <td>{kindLabel(d.kind)}</td>
              <td>{d.description ?? "—"}</td>
              <td>{humanSize(d.size_bytes)}</td>
              <td>{fmtDate(d.created_at)}</td>
              <td>
                <a href={d.download_url} target="_blank" rel="noreferrer">
                  Download
                </a>
              </td>
              <td>
                {canEdit && (
                  <button
                    type="button"
                    className="btn-danger"
                    onClick={async () => {
                      setRowError(null);
                      try {
                        // 204: no body — unwrap() would treat the empty
                        // success as an error, so await without unwrapping.
                        await api.DELETE(
                          "/api/v1/students/{student_id}/documents/{document_id}",
                          {
                            params: {
                              path: {
                                student_id: studentId,
                                document_id: d.id,
                              },
                            },
                          },
                        );
                        q.reload();
                      } catch (err) {
                        setRowError(problemMessage(err));
                      }
                    }}
                  >
                    Delete
                  </button>
                )}
              </td>
            </tr>
          ))}
        </DataTable>
      )}
      {rowError && <ErrorBanner message={rowError} />}
      {canEdit && (
        <form className="inline-form" onSubmit={upload} noValidate>
          <Field label="Kind">
            <select name="kind" defaultValue="document">
              <option value="document">Document</option>
              <option value="passport">Passport photo</option>
            </select>
          </Field>
          <Field label="File">
            <input name="file" type="file" accept=".pdf,image/*" />
          </Field>
          <Field label="Description">
            <input name="description" placeholder="e.g. Term 1 report card" />
          </Field>
          <button type="submit" disabled={busy}>
            Upload
          </button>
        </form>
      )}
      {uploadError && <ErrorBanner message={uploadError} />}
      {done && <p className="loading">{done}</p>}
    </Panel>
  );
}

function StudentDetailPageInner() {
  const { profile } = useAuth();
  const { studentId } = useParams<{ studentId: string }>();
  const canEdit = hasPermission(profile, "students.edit");
  const q = useApiQuery(
    () =>
      unwrap(
        api.GET("/api/v1/students/{student_id}", {
          params: { path: { student_id: studentId ?? "" } },
        }),
      ),
    [studentId],
  );
  // One documents query shared by the header's passport portrait and the
  // documents panel (owner brief A1).
  const docsQ = useApiQuery(
    () =>
      unwrap(
        api.GET("/api/v1/students/{student_id}/documents", {
          params: { path: { student_id: studentId ?? "" } },
        }),
      ),
    [studentId],
  );
  const [rowError, setRowError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  if (!studentId) return <Navigate to="/students" replace />;
  const student = q.data;

  // A1: passport-sized image top-right — the MOST RECENT passport document.
  const passports = (docsQ.data ?? []).filter((d) => d.kind === "passport");
  const passport = passports.reduce<StudentDocument | null>(
    (latest, d) => (latest === null || d.created_at > latest.created_at ? d : latest),
    null,
  );

  return (
    <section>
      <p>
        <Link to="/students">← Students</Link>
      </p>
      <h2>Student details</h2>
      {q.loading && <Loading />}
      {q.error && <ErrorBanner message={q.error} />}
      {student && (
        <>
          <Panel title={`${student.first_name} ${student.last_name}`}>
            <div className="detail-head">
              <div className="detail-fields">
            <p>
              <strong>Admission no.:</strong> {student.admission_no ?? "—"}
            </p>
            <p>
              <strong>Sex:</strong>{" "}
              {student.sex === "m"
                ? "Male"
                : student.sex === "f"
                  ? "Female"
                  : (student.sex ?? "—")}
            </p>
            <p>
              <strong>Date of birth:</strong> {fmtDate(student.dob) || "—"}
            </p>
            <p>
              <strong>Status:</strong> {student.status}
            </p>
              </div>
              {passport ? (
                <img
                  className="passport-photo"
                  src={passport.download_url}
                  alt={`${student.first_name} ${student.last_name} passport photo`}
                />
              ) : (
                canEdit && (
                  <span className="hint no-photo">No passport yet — add one below.</span>
                )
              )}
            </div>
            {student.status === "archived" && canEdit && (
              <p>
                <button
                  type="button"
                  onClick={async () => {
                    setRowError(null);
                    setDone(null);
                    try {
                      await unwrap(
                        api.POST("/api/v1/students/{student_id}/unarchive", {
                          params: {
                            header: { "Idempotency-Key": newIdempotencyKey() },
                            path: { student_id: student.id },
                          },
                          body: { version: student.version },
                        }),
                      );
                      setDone(`${student.first_name} ${student.last_name} restored`);
                      q.reload();
                    } catch (err) {
                      setRowError(problemMessage(err));
                    }
                  }}
                >
                  Unarchive
                </button>
              </p>
            )}
            {rowError && <ErrorBanner message={rowError} />}
            {done && <p className="loading">{done}</p>}
          </Panel>
          <DocumentsPanel studentId={student.id} canEdit={canEdit} q={docsQ} />
        </>
      )}
    </section>
  );
}

export function StudentDetailPage() {
  const { profile } = useAuth();
  if (!hasPermission(profile, "students.view_details")) {
    return (
      <section>
        <h2>Student details</h2>
        <ErrorBanner message="You do not have permission to view student details." />
      </section>
    );
  }
  return <StudentDetailPageInner />;
}
