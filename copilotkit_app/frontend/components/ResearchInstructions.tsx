"use client";

// Standing instructions for the fund-researcher subagent. Stored on the backend
// (Test_backend/research_settings.py), applied to every research run.

import { useEffect, useRef, useState } from "react";
import { BACKEND_URL } from "@/lib/chats";

const MAX = 4000;

const EXAMPLES = [
  "Always benchmark against the category average and Nifty 500 TRI.",
  "Include downside capture, max drawdown and 3Y rolling returns.",
  "Write for a client: plain language, summary in 3 bullets, risks first.",
];

async function load(): Promise<string> {
  const res = await fetch(`${BACKEND_URL}/research/instructions`);
  if (!res.ok) throw new Error(String(res.status));
  return (await res.json()).instructions ?? "";
}

async function save(instructions: string): Promise<string> {
  const res = await fetch(`${BACKEND_URL}/research/instructions`, {
    method: "PUT",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ instructions }),
  });
  if (!res.ok) throw new Error(String(res.status));
  return (await res.json()).instructions ?? "";
}

export function ResearchInstructions() {
  const [open, setOpen] = useState(false);
  const [saved, setSaved] = useState("");
  const [draft, setDraft] = useState("");
  const [status, setStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    load()
      .then((t) => {
        setSaved(t);
        setDraft(t);
      })
      .catch(() => {});
  }, []);

  // Close on outside click / Escape.
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (boxRef.current && !boxRef.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const onSave = async () => {
    setStatus("saving");
    try {
      const t = await save(draft);
      setSaved(t);
      setDraft(t);
      setStatus("saved");
      setTimeout(() => setStatus("idle"), 1500);
    } catch {
      setStatus("error");
    }
  };

  const dirty = draft.trim() !== saved.trim();

  return (
    <div className="ri" ref={boxRef}>
      <button
        className={`ri-toggle ${saved ? "has-instructions" : ""} ${open ? "is-open" : ""}`}
        onClick={() => setOpen((v) => !v)}
        title="Standing instructions for the research subagent"
        aria-expanded={open}
      >
        Instructions
        {saved && <span className="ri-dot" aria-label="instructions set" />}
      </button>
      {open && (
        <div className="ri-pop" role="dialog" aria-label="Research instructions">
          <p className="ri-title">Research instructions</p>
          <p className="ri-desc">
            Applied to every deep research run by the research subagent.
          </p>
          <textarea
            className="ri-text"
            value={draft}
            maxLength={MAX}
            rows={7}
            placeholder={"e.g.\n" + EXAMPLES.map((e) => `- ${e}`).join("\n")}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && dirty) {
                e.preventDefault();
                void onSave();
              }
            }}
          />
          <div className="ri-foot">
            <span className="ri-count">
              {draft.length}/{MAX}
            </span>
            {status === "error" && <span className="ri-error">Couldn&apos;t save</span>}
            {dirty && (
              <button className="ri-secondary" onClick={() => setDraft(saved)}>
                Reset
              </button>
            )}
            <button className="ri-save" onClick={onSave} disabled={!dirty || status === "saving"}>
              {status === "saving" ? "Saving…" : status === "saved" ? "Saved ✓" : "Save"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
