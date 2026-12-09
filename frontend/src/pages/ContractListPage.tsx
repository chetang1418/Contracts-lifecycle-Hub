import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useApi } from "../api/ApiContext";
import type { ContractListItem, ContractStatus, ContractType } from "../api/types";
import { StatusBadge } from "../components/StatusBadge";
import { CONTRACT_TYPE_LABELS, formatDate, formatMoney, humanize } from "../lib/format";

const STATUSES: ContractStatus[] = [
  "draft", "pending_approval", "approved", "out_for_signature", "active", "expired", "terminated",
];

export function ContractListPage() {
  const api = useApi();
  const [params] = useSearchParams();
  const [status, setStatus] = useState<ContractStatus | "">((params.get("status") as ContractStatus) ?? "");
  const [type, setType] = useState<ContractType | "">("");
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<ContractListItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .listContracts({ status: status || undefined, contract_type: type || undefined, q: q || undefined })
      .then((data) => !cancelled && setRows(data))
      .catch((e: Error) => !cancelled && setError(e.message));
    return () => {
      cancelled = true;
    };
  }, [api, status, type, q]);

  return (
    <section>
      <div className="page-header">
        <h2>Contracts</h2>
        <div className="row">
          <Link className="button" to="/contracts/import-sow">Import SOW (AI)</Link>
          <Link className="button primary" to="/contracts/new">New contract</Link>
        </div>
      </div>

      <div className="filters">
        <label>
          <span>Search</span>
          <input value={q} placeholder="Title contains…" onChange={(e) => setQ(e.target.value)} />
        </label>
        <label>
          <span>Status</span>
          <select value={status} onChange={(e) => setStatus(e.target.value as ContractStatus | "")}>
            <option value="">All</option>
            {STATUSES.map((s) => <option key={s} value={s}>{humanize(s)}</option>)}
          </select>
        </label>
        <label>
          <span>Type</span>
          <select value={type} onChange={(e) => setType(e.target.value as ContractType | "")}>
            <option value="">All</option>
            {Object.entries(CONTRACT_TYPE_LABELS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>
      </div>

      {error && <div role="alert" className="error">{error}</div>}
      {rows === null && !error && <p className="muted">Loading…</p>}
      {rows?.length === 0 && <p className="muted">No contracts found.</p>}
      {rows && rows.length > 0 && (
        <table>
          <thead>
            <tr>
              <th>Title</th><th>Type</th><th>Counterparty</th><th>Status</th>
              <th className="num">Value</th><th>End date</th><th>Owner</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => (
              <tr key={c.id}>
                <td><Link to={`/contracts/${c.id}`}>{c.title}</Link></td>
                <td>{CONTRACT_TYPE_LABELS[c.contract_type]}</td>
                <td>{c.counterparty?.name ?? "—"}</td>
                <td><StatusBadge status={c.status} /></td>
                <td className="num">{formatMoney(c.value, c.currency)}</td>
                <td>{formatDate(c.end_date)}</td>
                <td>{c.owner.full_name}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
