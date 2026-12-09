import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";
import { useApi } from "../api/ApiContext";
import type { AssistantStatus, ChatReply, ChatTurn, User } from "../api/types";
import { humanize } from "../lib/format";

interface Message extends ChatTurn {
  refused?: boolean;
  sources?: ChatReply["sources"];
}

const SUGGESTIONS = [
  "Which of my contracts expire in the next 90 days?",
  "What is waiting for my approval?",
  "Summarise the deliverables in my SOWs",
];

export function ChatAssistant({ user }: { user: User }) {
  const api = useApi();
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState<AssistantStatus | null>(null);
  const [messages, setMessages] = useState<Message[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (open && !status) api.assistantStatus().then(setStatus).catch(() => setStatus(null));
  }, [api, open, status]);

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: "end" });
  }, [messages, busy]);

  async function send(question: string) {
    const text = question.trim();
    if (!text || busy) return;
    const history: ChatTurn[] = messages.map(({ role, content }) => ({ role, content }));
    setMessages((m) => [...m, { role: "user", content: text }]);
    setInput("");
    setBusy(true);
    setError(null);
    try {
      const reply = await api.chat(text, history);
      setMessages((m) => [...m, { role: "assistant", content: reply.answer, refused: reply.refused,
                                  sources: reply.sources }]);
    } catch (e) {
      setError(e instanceof Error ? e.message : "The assistant could not answer");
    } finally {
      setBusy(false);
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    void send(input);
  }

  const modeLabel = status
    ? status.mode === "generative" ? `Generative AI (${status.provider})` : "Search only (no AI model configured)"
    : "";

  return (
    <>
      <button className="chat-fab" aria-label="Ask CLM Assistant" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        {open ? "×" : "Ask AI"}
      </button>
      {open && (
        <section className="chat-panel" role="dialog" aria-label="CLM Assistant">
          <header className="chat-header">
            <div>
              <strong>CLM Assistant</strong>
              {modeLabel && <span className="chat-mode">{modeLabel}</span>}
            </div>
            <div className="chat-scope">Answers are limited to what the {humanize(user.role)} role can see.</div>
          </header>

          <div className="chat-body">
            {messages.length === 0 && (
              <div className="chat-empty">
                <p className="muted">Ask about your contracts, approvals, obligations or SOW documents.</p>
                {SUGGESTIONS.map((s) => (
                  <button key={s} className="chat-suggestion" onClick={() => void send(s)}>{s}</button>
                ))}
              </div>
            )}
            {messages.map((m, i) => (
              <div key={i} className={`chat-msg ${m.role}${m.refused ? " refused" : ""}`}>
                <div className="chat-text">{m.content}</div>
                {m.sources && m.sources.length > 0 && (
                  <div className="chat-sources">
                    Sources:{" "}
                    {m.sources.map((s, j) => (
                      <span key={s.contract_id}>
                        {j > 0 && ", "}
                        <Link to={`/contracts/${s.contract_id}`}>{s.title}</Link>
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))}
            {busy && <div className="chat-msg assistant typing" aria-live="polite">Thinking…</div>}
            {error && <div role="alert" className="error">{error}</div>}
            <div ref={endRef} />
          </div>

          <form className="chat-input" onSubmit={submit}>
            <input aria-label="Ask a question" placeholder="Ask a question…" value={input} maxLength={2000}
                   onChange={(e) => setInput(e.target.value)} />
            <button className="primary" type="submit" disabled={busy || !input.trim()}>Send</button>
          </form>
        </section>
      )}
    </>
  );
}
