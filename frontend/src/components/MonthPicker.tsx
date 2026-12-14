import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ChevronDown, ChevronLeft, ChevronRight } from "lucide-react";
import { createPortal } from "react-dom";
import { currentMonthIso, formatMonthLong } from "../utils/format";

const SHORT_MONTHS = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "Jun",
  "Jul",
  "Aug",
  "Sep",
  "Oct",
  "Nov",
  "Dec",
];

interface MonthPickerProps {
  month: string;
  onChangeMonth: (month: string) => void;
}

export function MonthPicker({ month, onChangeMonth }: MonthPickerProps) {
  const [open, setOpen] = useState(false);
  const [pickerYear, setPickerYear] = useState(
    () => Number(month.split("-")[0]) || new Date().getFullYear(),
  );
  const [coords, setCoords] = useState({ top: 0, left: 0 });
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  const curCalMonth = currentMonthIso();

  useEffect(() => {
    setPickerYear(Number(month.split("-")[0]) || new Date().getFullYear());
  }, [month]);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;
    function updatePos() {
      if (!triggerRef.current) return;
      const rect = triggerRef.current.getBoundingClientRect();
      const width = 264;
      const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8));
      setCoords({ top: Math.max(6, Math.min(rect.bottom + 6, window.innerHeight - 260)), left });
    }
    updatePos();
    window.addEventListener("resize", updatePos);
    window.addEventListener("scroll", updatePos, true);
    return () => {
      window.removeEventListener("resize", updatePos);
      window.removeEventListener("scroll", updatePos, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    function onPointerDown(e: PointerEvent) {
      const target = e.target as Node | null;
      if (!target) return;
      if (triggerRef.current?.contains(target) || panelRef.current?.contains(target)) {
        return;
      }
      setOpen(false);
    }
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        e.stopImmediatePropagation();
        setOpen(false);
        triggerRef.current?.focus();
      }
    }
    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown, true);
      document.removeEventListener("keydown", onKeyDown, true);
    };
  }, [open]);

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className="month-picker-btn"
        aria-haspopup="dialog"
        aria-expanded={open}
        data-testid="month-picker-trigger"
        onClick={() => setOpen((o) => !o)}
      >
        <span>{month ? formatMonthLong(month) : "All time"}</span>
        <ChevronDown
          size={15}
          className={`dropdown-trigger-chevron${open ? " open" : ""}`}
          aria-hidden="true"
        />
      </button>

      {open &&
        createPortal(
          <div
            ref={panelRef}
            className="popover-portal"
            role="dialog"
            aria-label="Choose month"
            style={{ top: coords.top, left: coords.left, width: 264 }}
          >
            <div className="row-flex" style={{ justifyContent: "space-between" }}>
              <button
                type="button"
                className="icon-nav-btn"
                aria-label="Previous picker year"
                disabled={pickerYear <= 1900}
                onClick={() => setPickerYear((y) => y - 1)}
              >
                <ChevronLeft size={15} />
              </button>
              <strong className="mono">{pickerYear}</strong>
              <button
                type="button"
                className="icon-nav-btn"
                aria-label="Next picker year"
                disabled={pickerYear >= 2100}
                onClick={() => setPickerYear((y) => y + 1)}
              >
                <ChevronRight size={15} />
              </button>
            </div>

            <div className="month-popover-grid">
              {SHORT_MONTHS.map((label, idx) => {
                const ym = `${pickerYear}-${String(idx + 1).padStart(2, "0")}`;
                const isSelected = ym === month;
                const isTodayCal = ym === curCalMonth;
                return (
                  <button
                    key={ym}
                    aria-pressed={isSelected}
                    autoFocus={isSelected || (!month && isTodayCal)}
                    type="button"
                    className={`month-cell-btn${isSelected ? " active" : ""}${isTodayCal ? " is-current-cal" : ""}`}
                    onClick={() => {
                      onChangeMonth(ym);
                      triggerRef.current?.focus();
                      setOpen(false);
                    }}
                  >
                    {label}
                  </button>
                );
              })}
            </div>

            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={() => {
                onChangeMonth(curCalMonth);
                triggerRef.current?.focus();
                setOpen(false);
              }}
            >
              Jump to current month ({curCalMonth})
            </button>
          </div>,
          document.body,
        )}
    </>
  );
}
