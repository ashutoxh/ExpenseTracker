import { useState } from "react";
import { Link } from "react-router-dom";
import { BillEditor } from "../components/BillEditor";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Plus, X } from "lucide-react";
import { api, type RadarCandidateOut } from "../api/client";
import { formatCents } from "../utils/format";

export function RadarPage() {
  const qc = useQueryClient();
  const radarQuery = useQuery({ queryKey: ["radar"], queryFn: () => api.getRadar() });

  const [candidate, setCandidate] = useState<RadarCandidateOut | null>(null);

  const dismissMut = useMutation({
    mutationFn: (c: NonNullable<typeof radarQuery.data>[number]) =>
      api.dismissRadar(c.merchant_id, c.cadence),
    onSuccess: () => void qc.invalidateQueries({ queryKey: ["radar"] }),
  });

  if (radarQuery.isLoading) return <div role="status">Checking recurring charges…</div>;
  if (radarQuery.error)
    return (
      <div className="status-bad" role="alert">
        {radarQuery.error.message}
        <button
          className="btn"
          disabled={radarQuery.isFetching}
          onClick={() => void radarQuery.refetch()}
        >
          Retry
        </button>
      </div>
    );
  const rows = radarQuery.data ?? [];

  return (
    <div className="stack-md">
      <div>
        <div className="muted">
          Detects weekly &amp; monthly charges (≥3 occurrences) and yearly subscriptions (≥2
          occurrences).
        </div>
      </div>

      <Link to="/template?tab=bills">Manage recurring bills</Link>
      {dismissMut.error && (
        <div className="status-bad" role="alert">
          {dismissMut.error.message}
        </div>
      )}
      {candidate && (
        <BillEditor
          month={candidate.next_expected_date.slice(0, 7)}
          candidate={candidate}
          onClose={() => setCandidate(null)}
        />
      )}
      {rows.length === 0 ? (
        <div className="card muted">
          No untracked recurring charges detected yet. Import 3+ months of statements to spot
          patterns.
        </div>
      ) : (
        <div className="card table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Merchant</th>
                <th>Cadence</th>
                <th>Count</th>
                <th>Next Expected</th>
                <th className="text-right">Monthly Est.</th>
                <th className="text-right">Yearly Est.</th>
                <th>Alerts</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={`${r.merchant_id}-${r.cadence}`}>
                  <td style={{ fontWeight: 600 }}>{r.merchant_name}</td>
                  <td>{r.cadence}</td>
                  <td className="mono">{r.occurrence_count}</td>
                  <td className="mono">{r.next_expected_date}</td>
                  <td className="mono text-right">{formatCents(r.monthly_cost_cents)}</td>
                  <td className="mono text-right">{formatCents(r.yearly_cost_cents)}</td>
                  <td>
                    <div className="row-flex">
                      {r.price_increase && (
                        <span className="badge-status status-warn">
                          ▲ Price hike ({formatCents(r.previous_amount_cents ?? 0)} →{" "}
                          {formatCents(r.last_amount_cents)})
                        </span>
                      )}
                      {r.missed_charge && (
                        <span className="badge-status status-bad">Missed charge</span>
                      )}
                    </div>
                  </td>
                  <td className="text-right">
                    <div className="row-flex" style={{ justifyContent: "flex-end" }}>
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        onClick={() => setCandidate(r)}
                      >
                        <Plus size={13} /> Add bill
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm btn-ghost"
                        disabled={dismissMut.isPending}
                        onClick={() => dismissMut.mutate(r)}
                      >
                        <X size={13} /> Dismiss
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
