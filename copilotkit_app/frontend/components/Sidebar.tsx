"use client";

import Link from "next/link";
import { useAppUI } from "@/components/Providers";
import { McpConnectButton } from "@/components/McpConnectButton";
import { relativeTime } from "@/lib/chats";
import { openCommandMenu, useShortcutLabel } from "@/components/CommandMenu";

/**
 * `collapsed` / `onCollapsedChange` override the app-wide sidebar state; the
 * landing page uses them to start as a slim rail without changing how the
 * chat screen's sidebar was left.
 */
export function Sidebar({
  collapsed,
  onCollapsedChange,
}: {
  collapsed?: boolean;
  onCollapsedChange?: (v: boolean) => void;
} = {}) {
  const { threadId, chats, newChat, openChat, deleteChat, ...ui } = useAppUI();
  const sidebarCollapsed = collapsed ?? ui.sidebarCollapsed;
  const setSidebarCollapsed = onCollapsedChange ?? ui.setSidebarCollapsed;
  const shortcut = useShortcutLabel();
  const searchTitle = `Search chats (${shortcut})`;

  const remove = async (id: string, title: string) => {
    if (!window.confirm(`Delete "${title}"? The agent will no longer recall it.`)) return;
    try {
      await deleteChat(id);
    } catch {
      window.alert("Could not delete the chat - is the backend running?");
    }
  };

  if (sidebarCollapsed) {
    return (
      <aside className="sidebar sidebar-rail">
        <button
          className="sidebar-rail-toggle"
          onClick={() => setSidebarCollapsed(false)}
          aria-label="Expand sidebar"
          title="Expand sidebar"
        >
          <span className="chev chev-right" aria-hidden="true" />
        </button>
        <button
          className="sidebar-rail-toggle"
          onClick={newChat}
          aria-label="New chat"
          title="New chat"
        >
          <span aria-hidden="true">+</span>
        </button>
        <button
          className="sidebar-rail-toggle"
          onClick={openCommandMenu}
          aria-label={searchTitle}
          title={searchTitle}
        >
          <span aria-hidden="true">⌕</span>
        </button>
      </aside>
    );
  }

  return (
    <aside className="sidebar">
      <div className="sidebar-head">
        <McpConnectButton compact />
        <button
          className="sidebar-collapse-btn"
          onClick={() => setSidebarCollapsed(true)}
          aria-label="Collapse sidebar"
          title="Collapse sidebar"
        >
          <span className="chev chev-left" aria-hidden="true" />
        </button>
      </div>

      <div className="sidebar-scroll">
        <div className="sidebar-section">
          <div className="chats-head">
            <p className="section-label">Chats</p>
            <div className="chats-actions">
              <button className="chats-search" onClick={newChat} title="New chat">
                <span aria-hidden="true">+</span> New
              </button>
              <button className="chats-search" onClick={openCommandMenu} title={searchTitle}>
                <span aria-hidden="true">⌕</span> Search
                <kbd>{shortcut}</kbd>
              </button>
            </div>
          </div>
          {chats.length === 0 ? (
            <p className="muted-caption">No chats yet - ask a question to start one.</p>
          ) : (
            <ul className="chat-list">
              {chats.map((c) => (
                <li key={c.thread_id}>
                  <div
                    className={`chat-item ${c.thread_id === threadId ? "chat-item-active" : ""}`}
                  >
                    <button
                      className="chat-item-open"
                      onClick={() => openChat(c.thread_id)}
                      title={c.title}
                      aria-current={c.thread_id === threadId ? "true" : undefined}
                    >
                      <span className="chat-item-title">{c.title}</span>
                      <span className="chat-item-meta">
                        {relativeTime(c.last_active_ms)} · {c.turns}{" "}
                        {c.turns === 1 ? "question" : "questions"}
                      </span>
                    </button>
                    <button
                      className="chat-item-delete"
                      onClick={() => remove(c.thread_id, c.title)}
                      aria-label={`Delete chat: ${c.title}`}
                      title="Delete chat"
                    >
                      ×
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      <div className="sidebar-foot">
        <Link href="/screener" className="btn">
          <span className="qa-icon" aria-hidden="true">⌕</span>
          Fund Screener
          <kbd className="btn-kbd">@</kbd>
        </Link>
      </div>
    </aside>
  );
}
