import { useLayoutEffect, useRef } from "react";
import { X } from "lucide-react";

interface ModalProps {
  ariaLabel: string;
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  onClose: () => void;
  children: React.ReactNode;
}

export function Modal({ ariaLabel, title, subtitle, onClose, children }: ModalProps) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const modal = ref.current;
    if (!modal) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    modal.showModal();
    (
      modal.querySelector<HTMLElement>('input:not([type="checkbox"]):not([disabled]),textarea') ??
      modal.querySelector<HTMLElement>("button")
    )?.focus({ preventScroll: true });
    return () => {
      modal.close();
      document.body.style.overflow = prevOverflow;
    };
  }, []);

  return (
    <dialog
      ref={ref}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={ariaLabel}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) {
          onClose();
        }
      }}
    >
      <div className="modal-panel">
        <div className="card-header" style={{ marginBottom: 0 }}>
          <div>
            {typeof title === "string" ? <h2 className="card-title">{title}</h2> : title}
            {subtitle && (
              <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                {subtitle}
              </div>
            )}
          </div>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            aria-label="Close"
            onClick={onClose}
          >
            <X size={15} />
          </button>
        </div>

        {children}
      </div>
    </dialog>
  );
}
