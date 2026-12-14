import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, HardDrive, RotateCcw } from "lucide-react";
import { Link } from "react-router-dom";
import { api, type BackupOut } from "../api/client";
import { Modal } from "../components/Modal";
import { useToast } from "../components/ToastProvider";
import "./Imports.css";

function backupLabel(backup: BackupOut) {
  if (backup.bucket === "daily") return "Daily";
  if (backup.bucket === "monthly") return "Monthly";
  if (backup.file_name.endsWith("-manual.db")) return "Manual";
  if (backup.file_name.endsWith("-pre-restore.db")) return "Before restore";
  if (backup.file_name.endsWith("-pre-migration.db")) return "Before update";
  if (backup.file_name.includes("-pre-undo-")) return "Before undo";
  return "Before import";
}

const localTime = new Intl.DateTimeFormat("en-US", { dateStyle: "medium", timeStyle: "short" });

export function SettingsPage() {
  const qc = useQueryClient();
  const { showToast } = useToast();
  const [selected, setSelected] = useState<BackupOut | null>(null);
  const [bucket, setBucket] = useState("");
  const accounts = useQuery({ queryKey: ["accounts"], queryFn: () => api.getAccounts() });
  const backups = useQuery({ queryKey: ["backups"], queryFn: () => api.getBackups() });

  const create = useMutation({
    mutationFn: () => api.createBackup(),
    onSuccess: async () => {
      setBucket("");
      await qc.invalidateQueries({ queryKey: ["backups"] });
      showToast("Backup created");
    },
  });

  const restore = useMutation({
    mutationFn: (id: string) => api.restoreBackup(id),
    onSuccess: async () => {
      setSelected(null);
      setBucket("");
      // Restoring can change every record, including the meaning of a saved ID.
      await qc.resetQueries();
      showToast("Database restored. A copy of your previous data is available below.");
    },
    onError: () => {
      void qc.invalidateQueries({ queryKey: ["backups"] });
    },
  });

  const busy = restore.isPending || create.isPending;
  const visible = (backups.data ?? []).filter((b) => !bucket || b.bucket === bucket);

  return (
    <div className="stack-md file-page">
      <section className="card stack-md">
        <div className="card-header">
          <h2 className="card-title">Local data</h2>
          <a href="/api/transactions/export.csv" className="btn btn-sm" download>
            <Download size={15} />
            Export transactions (CSV)
          </a>
        </div>
        <div className="muted">
          Statements and backups stay on this computer. Database backups include your ledger and
          settings. Original statement files are stored separately.
        </div>
        <div className="card-header">
          <h3 className="card-title">Accounts</h3>
          <Link to="/accounts">Manage accounts</Link>
        </div>
        {accounts.isError ? (
          <div role="alert">
            Couldn’t load accounts.{" "}
            <button className="btn btn-sm" type="button" onClick={() => void accounts.refetch()}>
              Retry
            </button>
          </div>
        ) : accounts.isPending ? (
          <div role="status">Loading accounts…</div>
        ) : (
          <div className="file-accounts">
            {accounts.data.map((a) => (
              <Link className="file-account" key={a.id} to={`/accounts?account_id=${a.id}`}>
                <strong>{a.name}</strong>
                <span className="muted file-caption">
                  {a.account_type.replace("_", " ")}
                  {a.last_four && ` · ••${a.last_four}`}
                  {!a.is_active && " · Archived"}
                </span>
              </Link>
            ))}
          </div>
        )}
      </section>
      <section className="card stack-md">
        <div className="card-header">
          <h2 className="card-title">Database backups</h2>
          <div className="row-flex">
            <select
              className="select"
              value={bucket}
              aria-label="Show backups"
              onChange={(e) => setBucket(e.target.value)}
            >
              <option value="">All backups</option>
              <option value="pre_import">Manual and recovery</option>
              <option value="daily">Daily</option>
              <option value="monthly">Monthly</option>
            </select>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              disabled={busy}
              onClick={() => create.mutate()}
            >
              <HardDrive size={16} />
              {create.isPending ? "Creating…" : "Create backup"}
            </button>
          </div>
        </div>
        <div className="muted">
          The app keeps 20 manual and recovery copies, 30 daily backups and 12 monthly backups.
          Daily and monthly copies are made on launch.
        </div>
        {create.isError && (
          <div role="alert" className="status-bad">
            Couldn’t create a backup. {create.error.message}
          </div>
        )}
        {backups.isError ? (
          <div role="alert">
            Couldn’t load backups.{" "}
            <button type="button" className="btn btn-sm" onClick={() => void backups.refetch()}>
              Retry
            </button>
          </div>
        ) : backups.isPending ? (
          <div role="status">Loading backups…</div>
        ) : visible.length === 0 ? (
          <div className="muted">No backups in this view.</div>
        ) : (
          <div
            className="table-wrap file-table"
            tabIndex={0}
            aria-label="Saved backups"
            role="region"
          >
            <table className="data-table">
              <thead>
                <tr>
                  <th>Created</th>
                  <th>Type</th>
                  <th className="text-right">Size</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {visible.map((b) => (
                  <tr key={b.id}>
                    <td>
                      <time dateTime={b.created_at}>
                        {localTime.format(new Date(b.created_at))}
                      </time>
                      <div className="file-caption muted">{b.file_name}</div>
                    </td>
                    <td>{backupLabel(b)}</td>
                    <td className="text-right file-nowrap">
                      {(b.size_bytes / 1024).toLocaleString("en-US", { maximumFractionDigits: 1 })}{" "}
                      KB
                    </td>
                    <td>
                      <div className="row-flex file-actions">
                        <a
                          href={`/api/settings/backups/download?backup_id=${encodeURIComponent(b.id)}`}
                          className="btn btn-sm"
                          download
                        >
                          <Download size={14} />
                          Download
                        </a>
                        <button
                          type="button"
                          className="btn btn-sm"
                          disabled={busy}
                          onClick={() => {
                            restore.reset();
                            setSelected(b);
                          }}
                        >
                          <RotateCcw size={14} />
                          Restore
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      {selected && (
        <Modal
          ariaLabel="Restore database"
          title="Restore this backup?"
          onClose={() => {
            if (!restore.isPending) setSelected(null);
          }}
        >
          <div className="stack-sm">
            <strong>
              {backupLabel(selected)} · {localTime.format(new Date(selected.created_at))}
            </strong>
            <div className="muted file-caption">{selected.file_name}</div>
          </div>
          <div>
            This will replace all ledger data with the selected backup. The app will verify the
            backup and save a recovery copy first. Original statement files stay in place.
          </div>
          {restore.isError && (
            <div className="status-bad" role="alert">
              {restore.error.message}
            </div>
          )}
          <div className="row-flex file-actions">
            <button type="button" className="btn" disabled={busy} onClick={() => setSelected(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-danger-outline"
              disabled={busy}
              onClick={() => restore.mutate(selected.id)}
            >
              {restore.isPending ? "Restoring…" : "Confirm restore"}
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
}
