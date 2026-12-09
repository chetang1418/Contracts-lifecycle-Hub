import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { useParams } from "react-router-dom";
import { useApi } from "../api/ApiContext";
import type { AuditEntry, Contract, Obligation, User } from "../api/types";
import { ApprovalPanel } from "../components/ApprovalPanel";
import { StatusBadge } from "../components/StatusBadge";
import { CONTRACT_TYPE_LABELS, formatDate, formatDateTime, formatMoney, humanize } from "../lib/format";
import { contractActions } from "../lib/permissions";

export function ContractDetailPage({ user }: { user: User }) {
  const api = useApi();
  const id = Number(useParams().id);
  const [contract, setContract] = useState<Contract | null>(null);
  const [obligations, setObligations] = useState<Obligation[]>([]);
  const [audit, setAudit] = useState<AuditEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const reload = useCallback(async () => {
    const [c, o, a] = await Promise.all([api.getContract(id), api.listObligations(id), api.audit(id)]);
    setContract(c);
    setObligations(o);
    setAudit(a);
  }, [api, id]);

  useEffect(() => {
    reload().catch((e: Error) => setError(e.message));
  }, [reload]);

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      await reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Action failed");
    } finally {
      setBusy(false);
    }
  }

  async function download(versionId: number, filename: string) {
    const blob = await api.downloadVersion(id, versionId);
    const url = URL.createObjectURL(blob);
    const a = Object.assign(document.createElement("a"), { href: url, download: filename });
    a.click();
    URL.revokeObjectURL(url);
  }

  if (!contract) return error ? <div role="alert" className="error">{error}</div> : <p className="muted">Loading…</p>;
  const actions = contractActions(contract, user);

  return (
    <section>
      <div className="page-header">
        <div>
          <h2>{contract.title}</h2>
          <StatusBadge status={contract.status} />
        </div>
        <div className="row">
          {actions.includes("submit") && (
            <button className="primary" disabled={busy} onClick={() => run(() => api.submit(id))}>Submit for approval</button>
          )}
          {actions.includes("sign") && (
            <button className="primary" disabled={busy} onClick={() => run(() => api.sendForSignature(id))}>Send for signature</button>
          )}
          {actions.includes("terminate") && (
            <button className="danger" disabled={busy}
                    onClick={() => window.confirm("Terminate this contract? This cannot be undone.") && run(() => api.terminate(id))}>
              Terminate
            </button>
          )}
        </div>
      </div>
      {error && <div role="alert" className="error">{error}</div>}

      <div className="grid-2">
        <div className="card">
          <h3>Details</h3>
          <dl className="details">
            <dt>Type</dt><dd>{CONTRACT_TYPE_LABELS[contract.contract_type]}</dd>
            <dt>Counterparty</dt><dd>{contract.counterparty?.name ?? "—"}</dd>
            <dt>Value</dt><dd>{formatMoney(contract.value, contract.currency)}</dd>
            <dt>Term</dt><dd>{formatDate(contract.start_date)} → {formatDate(contract.end_date)}</dd>
            <dt>Renewal</dt>
            <dd>{contract.auto_renew ? `Auto-renews every ${contract.renewal_term_months} months` : "Manual"}
              {" · "}{contract.notice_period_days} days' notice</dd>
            {contract.payment_terms && (<><dt>Payment terms</dt><dd>{contract.payment_terms}</dd></>)}
            <dt>Owner</dt><dd>{contract.owner.full_name}</dd>
            {contract.signed_at && (<><dt>Signed</dt><dd>{formatDateTime(contract.signed_at)}</dd></>)}
            {contract.esign_envelope_id && (<><dt>Envelope</dt><dd className="mono">{contract.esign_envelope_id}</dd></>)}
          </dl>
        </div>

        <div className="card">
          <h3>Approvals</h3>
          <ApprovalPanel contract={contract} user={user}
                         onDecide={(stepId, decision, comments) => run(() => api.decide(stepId, decision, comments))} />
        </div>

        <div className="card">
          <div className="card-header">
            <h3>Documents</h3>
            {actions.includes("upload") && (
              <>
                <button disabled={busy} onClick={() => fileInput.current?.click()}>Upload version</button>
                <input ref={fileInput} type="file" hidden accept=".pdf,.doc,.docx" aria-label="Upload document"
                       onChange={(e) => {
                         const file = e.target.files?.[0];
                         if (file) run(() => api.uploadVersion(id, file));
                         e.target.value = "";
                       }} />
              </>
            )}
          </div>
          {contract.versions.length === 0 ? (
            <p className="muted">No documents yet — upload the draft to submit it for approval.</p>
          ) : (
            <table>
              <tbody>
                {[...contract.versions].reverse().map((v) => (
                  <tr key={v.id}>
                    <td>v{v.version_no}</td>
                    <td><button className="link" onClick={() => download(v.id, v.filename)}>{v.filename}</button></td>
                    <td className="muted">{Math.ceil(v.size_bytes / 1024)} KB</td>
                    <td className="muted">{v.uploaded_by.full_name}, {formatDateTime(v.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>

        <ObligationsCard obligations={obligations}
                         onAdd={(description, due) => run(() => api.createObligation(id, { description, due_date: due || null }))}
                         onToggle={(o) => run(() => api.updateObligation(o.id, { status: o.status === "open" ? "completed" : "open" }))} />

        <div className="card span-2">
          <h3>Audit trail</h3>
          <ul className="audit">
            {audit.map((a) => (
              <li key={a.id}>
                <span className="muted">{formatDateTime(a.created_at)}</span> — <strong>{humanize(a.action)}</strong>
                {" by "}{a.user?.full_name ?? "system"}
                {a.details?.comments ? <span className="muted"> · “{String(a.details.comments)}”</span> : null}
              </li>
            ))}
          </ul>
        </div>
      </div>
    </section>
  );
}

function ObligationsCard({ obligations, onAdd, onToggle }: {
  obligations: Obligation[];
  onAdd: (description: string, due: string) => void;
  onToggle: (o: Obligation) => void;
}) {
  const [description, setDescription] = useState("");
  const [due, setDue] = useState("");

  function add(e: FormEvent) {
    e.preventDefault();
    if (!description.trim()) return;
    onAdd(description.trim(), due);
    setDescription("");
    setDue("");
  }

  return (
    <div className="card">
      <h3>Obligations</h3>
      {obligations.length === 0 && <p className="muted">No obligations tracked.</p>}
      <ul className="obligations">
        {obligations.map((o) => (
          <li key={o.id}>
            <label>
              <input type="checkbox" checked={o.status === "completed"} onChange={() => onToggle(o)} />
              <span className={o.status === "completed" ? "done" : undefined}>{o.description}</span>
            </label>
            <span className="muted">{formatDate(o.due_date)}</span>
          </li>
        ))}
      </ul>
      <form className="row" onSubmit={add}>
        <input aria-label="Obligation" placeholder="e.g. Quarterly SLA report" value={description}
               onChange={(e) => setDescription(e.target.value)} />
        <input aria-label="Due date" type="date" value={due} onChange={(e) => setDue(e.target.value)} />
        <button type="submit">Add</button>
      </form>
    </div>
  );
}
