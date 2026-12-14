import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, Plus } from "lucide-react";
import { createPortal } from "react-dom";
import { api, type GroupOut, type SectionOut } from "../api/client";
import { parseDollarInputToCents } from "../utils/format";

interface GroupPickerProps {
  sections: SectionOut[];
  value: number;
  suggestedGroupId?: number | null;
  recentGroupIds?: number[];
  onSelect: (groupId: number) => void;
  onGroupCreated: (created: GroupOut) => void;
  ariaLabel?: string;
}

export function GroupPicker({
  sections,
  value,
  suggestedGroupId,
  recentGroupIds = [],
  onSelect,
  onGroupCreated,
  ariaLabel = "Choose group",
}: GroupPickerProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [highlightedIdx, setHighlightedIdx] = useState(0);
  const [creating, setCreating] = useState(false);
  const [newName, setNewName] = useState("");
  const [sectionId, setSectionId] = useState<number | "new">(
    sections[1]?.id ?? sections[0]?.id ?? 1,
  );
  const [newSectionName, setNewSectionName] = useState("");
  const [capInput, setCapInput] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [coords, setCoords] = useState({ top: 0, left: 0, maxHeight: 360 });

  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  const allGroups = useMemo(() => {
    const list: GroupOut[] = [];
    for (const s of sections) {
      for (const g of s.groups) list.push(g);
    }
    return list;
  }, [sections]);

  const currentGroup = allGroups.find((g) => g.id === value);
  const suggestedGroup = suggestedGroupId
    ? allGroups.find((g) => g.id === suggestedGroupId)
    : undefined;
  const recentGroups = recentGroupIds
    .map((id) => allGroups.find((g) => g.id === id))
    .filter((g): g is GroupOut => Boolean(g));

  const filteredSections = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return sections;
    return sections
      .map((s) => ({
        ...s,
        groups: s.groups.filter(
          (g) => g.name.toLowerCase().includes(q) || s.name.toLowerCase().includes(q),
        ),
      }))
      .filter((s) => s.groups.length > 0);
  }, [sections, query]);

  const flatGroups = useMemo(() => filteredSections.flatMap((s) => s.groups), [filteredSections]);

  useEffect(() => {
    setHighlightedIdx(0);
  }, [query, open]);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current) return;

    function updatePosition() {
      if (!triggerRef.current) return;
      const rect = triggerRef.current.getBoundingClientRect();
      const panelWidth = 316;
      const maxH = 360;
      const spaceBelow = window.innerHeight - rect.bottom - 10;
      const spaceAbove = rect.top - 10;
      const openUpward = spaceBelow < 240 && spaceAbove > spaceBelow;
      const availableH = Math.max(180, Math.min(maxH, openUpward ? spaceAbove : spaceBelow));
      const actualH = Math.min(panelRef.current?.offsetHeight || availableH, availableH);
      const top = openUpward ? Math.max(8, rect.top - actualH - 4) : rect.bottom + 4;
      const left = Math.max(8, Math.min(rect.left, window.innerWidth - panelWidth - 8));
      setCoords({ top, left, maxHeight: availableH });
    }

    function onScroll(e: Event) {
      const target = e.target as Node | null;
      if (target && panelRef.current?.contains(target)) return;
      updatePosition();
    }

    updatePosition();
    window.addEventListener("resize", updatePosition);
    window.addEventListener("scroll", onScroll, true);
    return () => {
      window.removeEventListener("resize", updatePosition);
      window.removeEventListener("scroll", onScroll, true);
    };
  }, [open, creating, filteredSections.length]);

  useEffect(() => {
    if (!open) return;

    function onPointerDown(e: PointerEvent) {
      const target = e.target as Node | null;
      if (!target) return;
      if (triggerRef.current?.contains(target) || panelRef.current?.contains(target)) {
        return;
      }
      setOpen(false);
      setCreating(false);
      setQuery("");
    }

    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        e.stopImmediatePropagation();
        setOpen(false);
        setCreating(false);
        setQuery("");
        triggerRef.current?.focus();
      } else if (!creating && flatGroups.length > 0) {
        if (e.key === "ArrowDown") {
          e.preventDefault();
          setHighlightedIdx((idx) => (idx + 1) % flatGroups.length);
        } else if (e.key === "ArrowUp") {
          e.preventDefault();
          setHighlightedIdx((idx) => (idx - 1 + flatGroups.length) % flatGroups.length);
        } else if (
          e.key === "Enter" &&
          document.activeElement?.tagName === "INPUT" &&
          panelRef.current?.contains(document.activeElement)
        ) {
          const picked = flatGroups[highlightedIdx];
          if (picked) {
            e.preventDefault();
            onSelect(picked.id);
            triggerRef.current?.focus();
            setOpen(false);
            setQuery("");
          }
        }
      }
    }

    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("keydown", onKeyDown, true);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown, true);
      document.removeEventListener("keydown", onKeyDown, true);
    };
  }, [open, creating, flatGroups, highlightedIdx, onSelect]);

  useLayoutEffect(() => {
    const panel = panelRef.current;
    const active = panel?.querySelector<HTMLElement>(".highlighted");
    if (
      active &&
      panel &&
      panel.contains(document.activeElement) &&
      document.activeElement?.tagName === "INPUT"
    ) {
      if (
        active.offsetTop < panel.scrollTop ||
        active.offsetTop + active.offsetHeight > panel.scrollTop + panel.clientHeight
      )
        active.scrollIntoView({ block: "nearest" });
    }
  }, [highlightedIdx]);

  async function handleCreateGroup() {
    if (!newName.trim()) {
      setErr("Group name is required");
      return;
    }
    setErr(null);
    const capCents = capInput.trim() ? parseDollarInputToCents(capInput) : null;
    if (capInput.trim() && (capCents === null || capCents <= 0)) {
      setErr("Monthly cap must be a positive dollar amount");
      return;
    }
    try {
      const created = await api.createGroup({
        name: newName.trim(),
        section_id: sectionId === "new" ? null : sectionId,
        new_section_name: sectionId === "new" ? newSectionName.trim() : null,
        monthly_cap_cents: capCents,
      });
      onGroupCreated(created);
      onSelect(created.id);
      triggerRef.current?.focus();
      setCreating(false);
      setOpen(false);
      setQuery("");
      setNewName("");
      setNewSectionName("");
      setCapInput("");
    } catch (e) {
      setErr(e instanceof Error ? e.message : "Failed to create group");
    }
  }

  return (
    <div style={{ position: "relative", minWidth: 190 }}>
      <button
        ref={triggerRef}
        type="button"
        className="btn btn-sm"
        style={{ width: "100%", justifyContent: "space-between", gap: 8 }}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={ariaLabel}
        onClick={() => {
          setOpen((prev) => {
            if (prev) {
              setCreating(false);
              setQuery("");
            }
            return !prev;
          });
        }}
      >
        <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {currentGroup ? `${currentGroup.section_name} > ${currentGroup.name}` : "Select group"}
        </span>
        <ChevronDown
          size={14}
          className={`dropdown-trigger-chevron${open ? " open" : ""}`}
          aria-hidden="true"
        />
      </button>

      {open &&
        createPortal(
          <div
            ref={panelRef}
            className="popover-portal"
            role="listbox"
            aria-label={ariaLabel}
            style={{
              top: coords.top,
              left: coords.left,
              width: 316,
              maxHeight: coords.maxHeight,
            }}
          >
            {!creating ? (
              <>
                <input
                  type="text"
                  className="input"
                  aria-label="Search groups"
                  placeholder="Search section or group..."
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  autoFocus
                />

                {suggestedGroup && (
                  <div className="stack-sm" style={{ gap: 4 }}>
                    <div className="muted" style={{ fontSize: "var(--type-label)" }}>
                      Suggested
                    </div>
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      style={{ justifyContent: "flex-start" }}
                      onClick={() => {
                        onSelect(suggestedGroup.id);
                        setOpen(false);
                        setQuery("");
                      }}
                    >
                      {suggestedGroup.section_name} &gt; {suggestedGroup.name}
                    </button>
                  </div>
                )}

                {recentGroups.length > 0 && !query && (
                  <div className="stack-sm" style={{ gap: 4 }}>
                    <div className="muted" style={{ fontSize: "var(--type-label)" }}>
                      Recent
                    </div>
                    <div className="row-flex" style={{ gap: 6 }}>
                      {recentGroups.slice(0, 4).map((g) => (
                        <button
                          key={g.id}
                          type="button"
                          className="btn btn-sm"
                          onClick={() => {
                            onSelect(g.id);
                            setOpen(false);
                            setQuery("");
                          }}
                        >
                          {g.name}
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                <div className="stack-sm" style={{ gap: 6 }}>
                  {filteredSections.map((sec) => (
                    <div key={sec.id} className="stack-sm" style={{ gap: 2 }}>
                      <div
                        className="muted"
                        style={{
                          fontSize: "var(--type-label)",
                          fontWeight: 600,
                          padding: "2px 6px",
                        }}
                      >
                        {sec.name}
                      </div>
                      {sec.groups.map((grp) => {
                        const flatIdx = flatGroups.findIndex((fg) => fg.id === grp.id);
                        const isHighlighted = flatIdx === highlightedIdx;
                        const isSelected = grp.id === value;
                        return (
                          <button
                            key={grp.id}
                            aria-pressed={isSelected}
                            type="button"
                            className={`dropdown-option${isSelected ? " selected" : ""}${isHighlighted ? " highlighted" : ""}`}
                            onMouseEnter={() => {
                              if (flatIdx >= 0) setHighlightedIdx(flatIdx);
                            }}
                            onClick={() => {
                              onSelect(grp.id);
                              triggerRef.current?.focus();
                              setOpen(false);
                              setQuery("");
                            }}
                          >
                            <span>{grp.name}</span>
                            {isSelected && <Check size={13} aria-hidden="true" />}
                          </button>
                        );
                      })}
                    </div>
                  ))}
                  {filteredSections.length === 0 && (
                    <div className="muted" style={{ fontSize: 12, padding: "6px 8px" }}>
                      No matching group. Create one below.
                    </div>
                  )}
                </div>

                <button type="button" className="btn btn-sm" onClick={() => setCreating(true)}>
                  <Plus size={14} /> New group
                </button>
              </>
            ) : (
              <div className="stack-sm">
                <div style={{ fontWeight: 600 }}>Create Group</div>
                <input
                  type="text"
                  className="input"
                  placeholder="Group name (e.g. Coffee)"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  autoFocus
                />
                <select
                  className="select"
                  aria-label="Parent section"
                  value={sectionId}
                  onChange={(e) =>
                    setSectionId(e.target.value === "new" ? "new" : Number(e.target.value))
                  }
                >
                  {sections
                    .filter((s) => s.name !== "System")
                    .map((s) => (
                      <option key={s.id} value={s.id}>
                        Section: {s.name}
                      </option>
                    ))}
                  <option value="new">+ Create new section...</option>
                </select>
                {sectionId === "new" && (
                  <input
                    type="text"
                    className="input"
                    placeholder="New section name"
                    value={newSectionName}
                    onChange={(e) => setNewSectionName(e.target.value)}
                  />
                )}
                <input
                  type="text"
                  className="input mono"
                  placeholder="Optional monthly cap ($)"
                  value={capInput}
                  onChange={(e) => setCapInput(e.target.value)}
                />
                {err && <div className="status-bad">{err}</div>}
                <div className="row-flex">
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={handleCreateGroup}
                  >
                    Create &amp; Apply
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    onClick={() => setCreating(false)}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}
          </div>,
          triggerRef.current?.closest("dialog") ?? document.body,
        )}
    </div>
  );
}
