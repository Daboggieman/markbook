/**
 * Reports screen (Phase 6): per published assessment — generate report
 * cards, list what's been published (student-named, versioned), download
 * via the audited presigned-URL endpoint, and request a per-student
 * transcript (202; the job appears when the worker renders it).
 *
 * Downloads open the presigned URL in a new tab — every download is
 * audited server-side (documents.downloaded).
 */
import type { components } from "@markbook/api-client";
import { useState } from "react";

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
  Pager,
} from "../components/ui";
import { usePagedQuery } from "../hooks/usePagedQuery";
import { unwrap, useApiQuery } from "../hooks/useApiQuery";
import { fmtDate } from "../lib/date";

type Assessment = components["schemas"]["AssessmentResponse"];
type DocumentItem = components["schemas"]["DocumentListItem"];

export function ReportsPage() {
  const { profile } = useAuth();
  const canReport = hasPermission(profile, "reports.view");
  const canTranscript = hasPermission(profile, "transcripts.generate");

  const publishedQ = useApiQuery(async () => {
    // Gated here, not by the early return below: hooks run before any
    // render gate, and a no-permission page must not fire requests.
    if (!canReport) return [] as Assessment[];
    const all = await unwrap(
      api.GET("/api/v1/assessments", {
        params: { query: { workflow_state: "published", page_size: 200 } },
      }),
    );
    return all.items as Assessment[];
  }, [canReport]);
  const [assessmentId, setAssessmentId] = useState("");
  const docsQ = usePagedQuery(
    (pageSize, cursor, before) =>
      assessmentId
        ? unwrap(
            api.GET("/api/v1/documents/assessment/{assessment_id}", {
              params: {
                path: { assessment_id: assessmentId },
                query: {
                  ...(before ? { before } : cursor ? { cursor } : {}),
                  page_size: pageSize,
                },
              },
            }),
          )
        : Promise.resolve({
            items: [] as DocumentItem[],
            total: 0,
            page_size: pageSize,
            next_cursor: null,
            prev_cursor: null,
          }),
    [assessmentId],
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // D1 (owner brief 2026-12-27): multi-select + select-all download.
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());

  if (!canReport) {
    return (
      <section>
        <h2>Reports</h2>
        <ErrorBanner message="You do not have permission to view reports." />
      </section>
    );
  }

  async function generateReportCards() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await unwrap(
        api.POST("/api/v1/documents/report-cards", {
          params: { header: { "Idempotency-Key": newIdempotencyKey() } },
          body: { assessment_id: assessmentId },
        }),
      );
      setNotice(
        `Report-card generation queued — job ${res.job_id?.slice(0, 8) ?? "?"}…; refresh to see the documents.`,
      );
    } catch (err) {
      setError(problemMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function requestTranscript(enrolmentId: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await unwrap(
        api.POST("/api/v1/documents/transcripts", {
          params: { header: { "Idempotency-Key": newIdempotencyKey() } },
          body: { enrolment_id: enrolmentId },
        }),
      );
      setNotice(
        `Transcript queued — job ${res.job_id?.slice(0, 8) ?? "?"}…; refresh to see the document.`,
      );
    } catch (err) {
      setError(problemMessage(err));
    } finally {
      setBusy(false);
    }
  }

  async function download(docId: string) {
    setBusy(true);
    setError(null);
    try {
      const res = await unwrap(
        api.GET("/api/v1/documents/{document_id}/download", {
          params: { path: { document_id: docId } },
        }),
      );
      window.open(res.url, "_blank", "noopener");
    } catch (err) {
      setError(problemMessage(err));
    } finally {
      setBusy(false);
    }
  }

  /** D1: bulk download for the selected document ids, then clear the
   * selection. Each open is a separate audited presigned-URL request. */
  async function downloadMany(docIds: string[]) {
    setBusy(true);
    setError(null);
    let ok = 0;
    try {
      for (const id of docIds) {
        const res = await unwrap(
          api.GET("/api/v1/documents/{document_id}/download", {
            params: { path: { document_id: id } },
          }),
        );
        window.open(res.url, "_blank", "noopener");
        ok += 1;
      }
      setSelected(new Set());
      setNotice(
        `Opened ${ok} download${ok === 1 ? "" : "s"} in new tab${ok === 1 ? "" : "s"}.`,
      );
    } catch (err) {
      setError(problemMessage(err));
    } finally {
      setBusy(false);
    }
  }

  const pageIds = docsQ.page.items.map((d) => d.id);
  const allSelected =
    pageIds.length > 0 && pageIds.every((id) => selected.has(id));
  const toggleAll = () => setSelected(new Set(allSelected ? [] : pageIds));
  const toggleOne = (id: string) => {
    const next = new Set(selected);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelected(next);
  };

  return (
    <section>
      <h2>Reports</h2>
      {publishedQ.loading && <Loading label="Loading published assessments…" />}
      {publishedQ.error && <ErrorBanner message={publishedQ.error} />}
      {publishedQ.data && publishedQ.data.length === 0 && (
        <Empty label="Nothing is published yet — publish an assessment first." />
      )}
      {publishedQ.data && publishedQ.data.length > 0 && (
        <Panel title="Published assessments">
          <Field label="Assessment">
            <select
              value={assessmentId}
              onChange={(e) => {
                setAssessmentId(e.target.value);
                setNotice(null);
                setError(null);
              }}
            >
              <option value="">—</option>
              {publishedQ.data.map((a: Assessment) => (
                <option key={a.id} value={a.id}>
                  {a.id.slice(0, 8)}… ({a.workflow_state})
                </option>
              ))}
            </select>
          </Field>
          {assessmentId && (
            <button type="button" onClick={generateReportCards} disabled={busy}>
              Generate report cards
            </button>
          )}
        </Panel>
      )}
      {notice && (
        <p role="status" className="hint">
          {notice}
        </p>
      )}
      {error && <ErrorBanner message={error} />}
      {assessmentId && docsQ.loading && <Loading label="Loading documents…" />}
      {assessmentId && docsQ.error && <ErrorBanner message={docsQ.error} />}
      {assessmentId && docsQ.page.items.length === 0 && !docsQ.loading && (
        <Empty label="No documents yet for this assessment." />
      )}
      {assessmentId && docsQ.page.items.length > 0 && (
        <Panel title="Published documents">
          <div className="inline-form">
            <label className="check">
              <input
                type="checkbox"
                checked={allSelected}
                onChange={toggleAll}
                aria-label="Select all documents on this page"
              />
              <span>Select all (this page)</span>
            </label>
            <button
              type="button"
              disabled={busy || selected.size === 0}
              onClick={() => downloadMany([...selected])}
            >
              Download selected ({selected.size})
            </button>
          </div>
          <DataTable
            headers={[
              "",
              "Student",
              "Kind",
              "Version",
              "Correction",
              "Published",
              "",
            ]}
          >
            {docsQ.page.items.map((d: DocumentItem) => (
              <tr key={d.id}>
                <td>
                  <input
                    type="checkbox"
                    checked={selected.has(d.id)}
                    onChange={() => toggleOne(d.id)}
                    aria-label={`Select ${d.student_name ?? d.id}`}
                  />
                </td>
                <td>{d.student_name ?? d.enrolment_id?.slice(0, 8)}</td>
                <td>{d.kind}</td>
                <td>v{d.doc_version}</td>
                <td>{d.correction_reason ?? "—"}</td>
                <td>{fmtDate(d.published_at)}</td>
                <td>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => download(d.id)}
                  >
                    Download
                  </button>
                  {canTranscript && d.enrolment_id && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => requestTranscript(d.enrolment_id!)}
                    >
                      Transcript
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </DataTable>
          <Pager
            canPrev={docsQ.canPrev}
            canNext={docsQ.canNext}
            onPrev={docsQ.prev}
            onNext={docsQ.next}
            range={docsQ.rangeText}
            pageSize={docsQ.pageSize}
            onPageSize={docsQ.setPageSize}
          />
        </Panel>
      )}
    </section>
  );
}
