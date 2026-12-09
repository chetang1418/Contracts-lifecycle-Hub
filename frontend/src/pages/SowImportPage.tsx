import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { useApi } from "../api/ApiContext";
import type { SowDraft, SowFieldName } from "../api/types";

type FormState = Record<SowFieldName, string> & { deliverables: string };

const FIELDS: { name: SowFieldName; label: string; type?: string; hint?: string }[] = [
  { name: "title", label: "Title" },
  { name: "counterparty_name", label: "Counterparty (supplier)" },
  { name: "client_name", label: "Client", hint: "For reference only" },
  { name: "value", label: "Value" },
  { name: "currency", label: "Currency" },
  { name: "start_date", label: "Start date", type: "date" },
  { name: "end_date", label: "End date", type: "date" },
  { name: "notice_period_days", label: "Notice period (days)", type: "number" },
  { name: "payment_terms", label: "Payment terms" },
];

const METHOD_LABELS: Record<string, string> = {
  "pdf-text": "Read from the PDF text",
  "pdf-text+ocr": "Read from PDF text and OCR",
  docx: "Read from the Word document",
  ocr: "Read with OCR",
  failed: "Could not read the file",
};

function toForm(draft: SowDraft): FormState {
  const form = {} as FormState;
  for (const { name } of FIELDS) form[name] = draft.fields[name]?.value == null ? "" : String(draft.fields[name].value);
  if (!form.currency) form.currency = "GBP";
  if (!form.notice_period_days) form.notice_period_days = "30";
  form.deliverables = draft.deliverables.join("\n");
  return form;
}

export function SowImportPage() {
  const api = useApi();
  const navigate = useNavigate();
  const [file, setFile] = useState<File | null>(null);
  const [draft, setDraft] = useState<SowDraft | null>(null);
  const [original, setOriginal] = useState<FormState | null>(null);
  const [form, setForm] = useState<FormState | null>(null);
  const [reviewed, setReviewed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function extract(e: FormEvent) {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const d = await api.extractSow(file);
      const f = toForm(d);
      setDraft(d);
      setOriginal(f);
      setForm(f);
      setReviewed(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not read the document");
    } finally {
      setBusy(false);
    }
  }

  function discard() {
    setDraft(null);
    setForm(null);
    setOriginal(null);
    setReviewed(false);
  }

  async function save() {
    if (!file || !form || !original) return;
    const edited = (Object.keys(form) as (keyof FormState)[])
      .filter((k) => form[k].trim() !== original[k].trim()).sort();
    setBusy(true);
    setError(null);
    try {
      const contract = await api.confirmSow(file, {
        title: form.title.trim(),
        counterparty_name: form.counterparty_name.trim() || null,
        value: form.value.trim() || null,
        currency: form.currency.trim().toUpperCase() || "GBP",
        start_date: form.start_date || null,
        end_date: form.end_date || null,
        notice_period_days: Number(form.notice_period_days) || 0,
        payment_terms: form.payment_terms.trim() || null,
        deliverables: form.deliverables.split("\n").map((d) => d.trim()).filter(Boolean),
        edited_fields: edited,
        reviewed,
      });
      navigate(`/contracts/${contract.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save");
    } finally {
      setBusy(false);
    }
  }

  const set = (name: keyof FormState, value: string) => setForm((f) => (f ? { ...f, [name]: value } : f));

  return (
    <section>
      <div className="page-header">
        <div>
          <h2>Import a Statement of Work</h2>
          <p className="muted">Upload a SOW (PDF, Word or a scanned image). The details are read automatically,
            then you check and correct them before anything is saved.</p>
        </div>
      </div>

      {!draft && (
        <form className="card row" onSubmit={extract}>
          <label className="sr-only" htmlFor="sow-file">SOW document</label>
          <input id="sow-file" type="file" accept=".pdf,.docx,.png,.jpg,.jpeg,.tif,.tiff"
                 onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          <button className="primary" type="submit" disabled={!file || busy}>
            {busy ? "Reading document…" : "Extract details"}
          </button>
        </form>
      )}
      {error && <div role="alert" className="error">{error}</div>}

      {draft && form && original && (
        <div className="grid-2">
          <div className="card">
            <div className="card-header">
              <h3>Review extracted details</h3>
              <span className="badge status-pending_approval">Draft — not saved</span>
            </div>
            <p className="muted">
              <span className="method">
                {(METHOD_LABELS[draft.method] ?? draft.method) +
                  (draft.method.includes("ocr") ? ` (${draft.pages} page${draft.pages === 1 ? "" : "s"})` : "")}
              </span>
              {" · "}{draft.filename}
            </p>
            {draft.warning && <div className="error">{draft.warning}</div>}

            <div className="sow-fields">
              {FIELDS.map(({ name, label, type, hint }) => {
                const evidence = draft.fields[name]?.evidence;
                const changed = form[name].trim() !== original[name].trim();
                const missing = !form[name].trim() && draft.missing.includes(name);
                return (
                  <div key={name} className={`sow-field${changed ? " edited" : ""}${missing ? " missing" : ""}`}>
                    <label htmlFor={`f-${name}`}>{label}</label>
                    <input id={`f-${name}`} type={type ?? "text"} value={form[name]}
                           onChange={(e) => set(name, e.target.value)} />
                    {changed && <span className="badge status-approved">Edited</span>}
                    {evidence && !changed && <div className="evidence" title="Where this was found">{evidence}</div>}
                    {missing && <div className="warn-text">Not found in the document — please fill in if needed.</div>}
                    {hint && <div className="muted small">{hint}</div>}
                  </div>
                );
              })}
              <div className="sow-field">
                <label htmlFor="f-deliverables">Deliverables (one per line)</label>
                <textarea id="f-deliverables" rows={5} value={form.deliverables}
                          onChange={(e) => set("deliverables", e.target.value)} />
                <div className="muted small">Each deliverable becomes a tracked obligation.</div>
              </div>
            </div>

            <label className="review-check">
              <input type="checkbox" checked={reviewed} onChange={(e) => setReviewed(e.target.checked)} />
              I have checked these details against the document
            </label>
            <div className="row">
              <button className="primary" disabled={!reviewed || busy || !form.title.trim()} onClick={save}>
                Validate and save
              </button>
              <button type="button" onClick={discard} disabled={busy}>Discard</button>
            </div>
          </div>

          <div className="card">
            <h3>Text read from the document</h3>
            <pre className="extracted-text">{draft.text_preview || "No text could be read."}</pre>
          </div>
        </div>
      )}
    </section>
  );
}
