"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { useAppUI } from "@/components/Providers";
import { relativeTime } from "@/lib/chats";

interface Command {
  id: string;
  section: "Actions" | "Chats";
  label: string;
  hint: string;
  icon: string;
  run: () => void;
  active?: boolean;
}

// Other components open the menu by dispatching this event (e.g. the
// sidebar's search button), so there is one menu and one key listener.
export const OPEN_COMMAND_MENU = "fund-analyst:open-command-menu";
export const openCommandMenu = () => window.dispatchEvent(new Event(OPEN_COMMAND_MENU));

// Shown in tooltips / hints: ⌘K on macOS, Ctrl K elsewhere. Resolved after
// mount so the server-rendered HTML and the first client render agree.
export function useShortcutLabel(): string {
  const [label, setLabel] = useState("Ctrl K");
  useEffect(() => {
    if (/Mac|iPhone|iPad/.test(navigator.platform)) setLabel("⌘K");
  }, []);
  return label;
}

const MAX_CHATS_WITHOUT_QUERY = 8;

/**
 * Ctrl/Cmd+K (anywhere) or a bare `@` (outside text fields): search past
 * chats by title and jump to one, start a new chat, or open the Screener.
 *
 * A page-level listener rather than an input interceptor: `CopilotChat`
 * renders its own textarea, and its `onSubmitMessage` hook cannot cancel a
 * send, so intercepting typed text there would still bill an agent turn.
 */
export function CommandMenu() {
  const router = useRouter();
  const { chats, threadId, newChat, openChat } = useAppUI();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);

  useEffect(() => {
    const show = () => {
      setQuery("");
      setActive(0);
      setOpen(true);
    };

    const onKey = (e: KeyboardEvent) => {
      // Ctrl/Cmd+K works from anywhere, including the chat input.
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        show();
        return;
      }
      if (e.key !== "@" || e.metaKey || e.ctrlKey || e.altKey) return;
      // A bare `@` opens the menu only outside a text field, so it never
      // interferes with typing an actual message.
      const el = e.target as HTMLElement | null;
      const tag = el?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || el?.isContentEditable) return;
      e.preventDefault();
      show();
    };

    window.addEventListener("keydown", onKey);
    window.addEventListener(OPEN_COMMAND_MENU, show);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener(OPEN_COMMAND_MENU, show);
    };
  }, []);

  useEffect(() => {
    if (open) inputRef.current?.focus();
  }, [open]);

  const matches = useMemo(() => {
    const q = query.trim().toLowerCase();
    const actions: Command[] = [
      {
        id: "new-chat",
        section: "Actions",
        label: "New chat",
        hint: "Start a fresh conversation",
        icon: "+",
        run: newChat,
      },
      {
        id: "screener",
        section: "Actions",
        label: "Fund Screener",
        hint: "Ranked returns and risk by category",
        icon: "⌕",
        run: () => router.push("/screener"),
      },
    ];
    const chatCmds: Command[] = chats.map((c) => ({
      id: c.thread_id,
      section: "Chats",
      label: c.title,
      hint: `${relativeTime(c.last_active_ms)} · ${c.turns} ${c.turns === 1 ? "question" : "questions"}`,
      icon: "◷",
      run: () => openChat(c.thread_id),
      active: c.thread_id === threadId,
    }));
    if (!q) return [...actions, ...chatCmds.slice(0, MAX_CHATS_WITHOUT_QUERY)];
    const hit = (c: Command) => `${c.label} ${c.hint}`.toLowerCase().includes(q);
    // While searching, chats first: that is what a typed query is usually for.
    return [...chatCmds.filter(hit), ...actions.filter(hit)];
  }, [query, chats, threadId, newChat, openChat, router]);

  // Keep the highlighted row in view while arrowing through a long list.
  useEffect(() => {
    listRef.current
      ?.querySelector<HTMLElement>(`[data-index="${active}"]`)
      ?.scrollIntoView({ block: "nearest" });
  }, [active]);

  const go = (cmd: Command | undefined) => {
    if (!cmd) return;
    setOpen(false);
    cmd.run();
  };

  if (!open) return null;

  return (
    <div
      className="cmdk-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Search chats and go to"
      onClick={() => setOpen(false)}
    >
      <div className="cmdk" onClick={(e) => e.stopPropagation()}>
        <div className="cmdk-field">
          <span className="cmdk-at" aria-hidden="true">⌕</span>
          <input
            id="command-menu-input"
            ref={inputRef}
            className="cmdk-input"
            value={query}
            placeholder="Search chats, or go to…"
            autoComplete="off"
            onChange={(e) => {
              setQuery(e.target.value);
              setActive(0);
            }}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                setOpen(false);
              } else if (e.key === "Enter") {
                e.preventDefault();
                go(matches[active]);
              } else if (e.key === "ArrowDown") {
                e.preventDefault();
                setActive((i) => Math.min(i + 1, matches.length - 1));
              } else if (e.key === "ArrowUp") {
                e.preventDefault();
                setActive((i) => Math.max(i - 1, 0));
              }
            }}
          />
          <kbd className="cmdk-esc">esc</kbd>
        </div>

        <ul className="cmdk-list" ref={listRef}>
          {matches.length === 0 && (
            <li className="cmdk-empty">No chats match “{query}”</li>
          )}
          {matches.map((c, i) => (
            <li key={c.id}>
              {(i === 0 || matches[i - 1].section !== c.section) && (
                <p className="cmdk-section">{c.section}</p>
              )}
              <button
                data-index={i}
                className={`cmdk-item ${i === active ? "is-active" : ""}`}
                onMouseEnter={() => setActive(i)}
                onClick={() => go(c)}
              >
                <span className="cmdk-icon" aria-hidden="true">{c.icon}</span>
                <span className="cmdk-text">
                  <span className="cmdk-label">{c.label}</span>
                  <span className="cmdk-hint">
                    {c.hint}
                    {c.active ? " · open now" : ""}
                  </span>
                </span>
                <span className="cmdk-arrow" aria-hidden="true">↵</span>
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
