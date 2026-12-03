"use client";

import {
  AlertTriangle,
  Bot,
  Check,
  Loader2,
  MessageSquarePlus,
  Pencil,
  RefreshCw,
  Search,
  SendHorizontal,
  Trash2,
  User,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";

import { AssistantMessage } from "@/components/copilot/answer";
import { MaintenanceAssistPanel } from "@/components/copilot/maintenance-assist";
import { UsagePanel } from "@/components/copilot/usage-panel";
import { Input } from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import {
  contextFromParams,
  copilotApi,
  suggestionsFor,
  type Conversation,
  type ConversationSummary,
  type CopilotStatus,
  type Message,
  type PageContext,
} from "@/lib/copilot";
import { formatDate } from "@/lib/operations";
import { cn } from "@/lib/utils";

type Tab = "chat" | "maintenance" | "usage";
const TABS: { id: Tab; label: string }[] = [
  { id: "chat", label: "Ask" },
  { id: "maintenance", label: "Maintenance assistant" },
  { id: "usage", label: "Usage" },
];

function errorText(err: unknown, fallback: string): string {
  if (err instanceof ApiError) {
    if (err.status === 429) return "You have sent many questions in the last minute. Wait a moment and retry.";
    return err.message;
  }
  return fallback;
}

function StatusBanner({ status }: { status: CopilotStatus | null }) {
  if (!status) return null;
  if (!status.enabled)
    return (
      <p className="rounded-lg border border-border bg-card/60 p-3 text-xs text-muted-foreground">
        The copilot is turned off for this deployment.
      </p>
    );
  if (status.mode === "grounded")
    return (
      <p className="flex gap-2 rounded-lg border border-warning/40 bg-warning/5 p-3 text-xs">
        <AlertTriangle className="mt-0.5 size-3.5 shrink-0 text-warning" aria-hidden />
        <span>
          No language model is configured, so answers list the records that match your question
          (alerts, predictions, work orders, analytics) without AI interpretation. Every figure
          still comes from your data.
        </span>
      </p>
    );
  return null;
}

function ContextChip({ context, onClear }: { context: PageContext; onClear?: () => void }) {
  const keys = Object.entries(context).filter(([k, v]) => v && k !== "page");
  if (!keys.length) return null;
  const label = keys.map(([k]) => k.replace("_id", "")).join(", ");
  return (
    <span className="inline-flex items-center gap-1 rounded-md border border-accent/40 bg-accent/5 px-1.5 py-0.5 text-[11px]">
      About this {label}
      {context.machine_id && (
        <Link href={`/machines/${context.machine_id}`} className="text-accent hover:underline">
          (open)
        </Link>
      )}
      {context.incident_id && (
        <Link href={`/incidents/${context.incident_id}`} className="text-accent hover:underline">
          (open)
        </Link>
      )}
      {onClear && (
        <button type="button" onClick={onClear} aria-label="Ask without this context" className="hover:text-foreground">
          <X className="size-3" aria-hidden />
        </button>
      )}
    </span>
  );
}

function ConversationList({
  items,
  activeId,
  loading,
  error,
  onSelect,
  onNew,
  onRename,
  onDelete,
  onReload,
}: {
  items: ConversationSummary[];
  activeId: string | null;
  loading: boolean;
  error: string | null;
  onSelect: (id: string) => void;
  onNew: () => void;
  onRename: (id: string, title: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
  onReload: () => void;
}) {
  const [filter, setFilter] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null);
  const shown = items.filter((c) => c.title.toLowerCase().includes(filter.trim().toLowerCase()));
  return (
    <aside className="flex min-h-0 min-w-0 flex-col gap-2 rounded-lg border border-border bg-card/40 p-2" aria-label="Conversations">
      <Button size="sm" onClick={onNew} className="w-full">
        <MessageSquarePlus aria-hidden /> New conversation
      </Button>
      <label className="relative">
        <span className="sr-only">Search conversations</span>
        <Search className="pointer-events-none absolute left-2 top-1/2 size-3.5 -translate-y-1/2 text-muted-foreground" aria-hidden />
        <Input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Search" className="pl-7" />
      </label>
      <div className="max-h-64 min-h-0 flex-1 overflow-y-auto lg:max-h-[calc(100vh-17rem)]">
        {loading && <p className="p-2 text-xs text-muted-foreground">Loading conversations…</p>}
        {error && (
          <p className="space-y-1 p-2 text-xs text-destructive">
            {error}{" "}
            <button type="button" className="underline" onClick={onReload}>
              Retry
            </button>
          </p>
        )}
        {!loading && !error && shown.length === 0 && (
          <p className="p-2 text-xs text-muted-foreground">
            {items.length ? "No conversation matches." : "No conversations yet. Ask a question to start one."}
          </p>
        )}
        <ul className="space-y-0.5">
          {shown.map((c) => (
            <li key={c.id}>
              {editing === c.id ? (
                <form
                  className="flex items-center gap-1 p-1"
                  onSubmit={async (e) => {
                    e.preventDefault();
                    if (draft.trim()) await onRename(c.id, draft.trim());
                    setEditing(null);
                  }}
                >
                  <Input value={draft} onChange={(e) => setDraft(e.target.value)} maxLength={200} autoFocus aria-label="Conversation title" />
                  <Button size="icon-xs" type="submit" aria-label="Save title">
                    <Check aria-hidden />
                  </Button>
                </form>
              ) : (
                <div
                  className={cn(
                    "group flex items-center gap-1 rounded-md px-2 py-1.5 text-xs",
                    c.id === activeId ? "bg-secondary" : "hover:bg-secondary/50",
                  )}
                >
                  <button type="button" className="min-w-0 flex-1 text-left" onClick={() => onSelect(c.id)} aria-current={c.id === activeId}>
                    <span className="block truncate font-medium">{c.title}</span>
                    <span className="block text-[10px] text-muted-foreground">
                      {formatDate(c.last_message_at ?? c.updated_at)} · {c.messages} message{c.messages === 1 ? "" : "s"}
                    </span>
                  </button>
                  {confirmDelete === c.id ? (
                    <span className="flex items-center gap-1">
                      <Button size="xs" variant="destructive" onClick={() => onDelete(c.id).then(() => setConfirmDelete(null))}>
                        Delete
                      </Button>
                      <Button size="icon-xs" variant="ghost" onClick={() => setConfirmDelete(null)} aria-label="Keep conversation">
                        <X aria-hidden />
                      </Button>
                    </span>
                  ) : (
                    <span className="flex opacity-100 transition-opacity md:opacity-0 md:group-hover:opacity-100 md:group-focus-within:opacity-100">
                      <Button
                        size="icon-xs"
                        variant="ghost"
                        aria-label={`Rename ${c.title}`}
                        onClick={() => {
                          setDraft(c.title);
                          setEditing(c.id);
                        }}
                      >
                        <Pencil aria-hidden />
                      </Button>
                      <Button size="icon-xs" variant="ghost" aria-label={`Delete ${c.title}`} onClick={() => setConfirmDelete(c.id)}>
                        <Trash2 aria-hidden />
                      </Button>
                    </span>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      </div>
    </aside>
  );
}

function UserBubble({ text }: { text: string }) {
  return (
    <div className="flex justify-end gap-2">
      <p className="max-w-[85%] whitespace-pre-wrap rounded-lg bg-secondary px-3 py-2 text-sm">{text}</p>
      <User className="mt-2 size-4 shrink-0 text-muted-foreground" aria-hidden />
    </div>
  );
}

function AssistantRow({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex gap-2">
      <Bot className="mt-1 size-4 shrink-0 text-accent" aria-hidden />
      <div className="min-w-0 flex-1 rounded-lg border border-border bg-card/70 p-3">{children}</div>
    </div>
  );
}

function Thread({
  messages,
  pending,
  sendError,
  onRetrySend,
  onRetryAnswer,
}: {
  messages: Message[];
  pending: string | null;
  sendError: { text: string; message: string } | null;
  onRetrySend: () => void;
  onRetryAnswer: () => void;
}) {
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [messages.length, pending, sendError]);
  const lastAssistant = [...messages].reverse().find((m) => m.role === "assistant");
  return (
    <div className="space-y-4" aria-live="polite">
      {messages.map((m) =>
        m.role === "user" ? (
          <UserBubble key={m.id} text={m.content} />
        ) : (
          <AssistantRow key={m.id}>
            <AssistantMessage message={m} onRetry={m.id === lastAssistant?.id ? onRetryAnswer : undefined} />
          </AssistantRow>
        ),
      )}
      {pending && (
        <>
          <UserBubble text={pending} />
          <AssistantRow>
            <p className="flex items-center gap-2 text-xs text-muted-foreground">
              <Loader2 className="size-3.5 animate-spin" aria-hidden /> Checking your records…
            </p>
          </AssistantRow>
        </>
      )}
      {sendError && (
        <>
          <UserBubble text={sendError.text} />
          <AssistantRow>
            <div className="flex flex-wrap items-center gap-2 text-xs text-destructive">
              <AlertTriangle className="size-3.5" aria-hidden /> {sendError.message}
              <Button size="sm" variant="outline" onClick={onRetrySend}>
                <RefreshCw aria-hidden /> Retry
              </Button>
            </div>
          </AssistantRow>
        </>
      )}
      <div ref={end} />
    </div>
  );
}

export function CopilotView() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const [tab, setTab] = useState<Tab>(() => {
    const t = params.get("tab");
    return t === "maintenance" || t === "usage" ? t : "chat";
  });
  const [status, setStatus] = useState<CopilotStatus | null>(null);
  const [list, setList] = useState<ConversationSummary[]>([]);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState<string | null>(null);
  const [activeId, setActiveId] = useState<string | null>(params.get("c"));
  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [convError, setConvError] = useState<string | null>(null);
  const [context, setContext] = useState<PageContext>(() => contextFromParams(params));
  const [input, setInput] = useState("");
  const [pending, setPending] = useState<string | null>(null);
  const [sendError, setSendError] = useState<{ text: string; message: string } | null>(null);
  const autoAsked = useRef(false);

  const loadList = useCallback(async () => {
    setListLoading(true);
    setListError(null);
    try {
      setList(await copilotApi.conversations());
    } catch (err) {
      setListError(errorText(err, "Could not load conversations"));
    } finally {
      setListLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    copilotApi.status(controller.signal).then(setStatus).catch(() => undefined);
    copilotApi
      .conversations(undefined, controller.signal)
      .then((items) => {
        setList(items);
        setListLoading(false);
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setListError(errorText(err, "Could not load conversations"));
        setListLoading(false);
      });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!activeId) return;
    const controller = new AbortController();
    copilotApi
      .conversation(activeId, controller.signal)
      .then((c) => {
        setConvError(null);
        setConversation(c);
        setContext((prev) => (Object.keys(prev).length ? prev : (c.context as PageContext)));
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        setConvError(errorText(err, "Could not load this conversation"));
      });
    return () => controller.abort();
  }, [activeId]);

  const selectConversation = useCallback(
    (id: string | null) => {
      setActiveId(id);
      setSendError(null);
      setConvError(null);
      const next = new URLSearchParams();
      if (id) next.set("c", id);
      router.replace(next.size ? `${pathname}?${next}` : pathname, { scroll: false });
    },
    [pathname, router],
  );

  const ask = useCallback(
    async (text: string) => {
      const question = text.trim();
      if (!question || pending) return;
      setPending(question);
      setSendError(null);
      setInput("");
      try {
        let id = activeId;
        if (!id) {
          const created = await copilotApi.create(Object.keys(context).length ? context : undefined);
          id = created.id;
        }
        const exchange = await copilotApi.ask(id, question, Object.keys(context).length ? context : undefined);
        setConversation((prev) => {
          const base: Conversation =
            prev && prev.id === id ? prev : { ...exchange.conversation, message_list: [] };
          return {
            ...base,
            ...exchange.conversation,
            message_list: [
              ...base.message_list,
              ...(exchange.user_message ? [exchange.user_message] : []),
              exchange.assistant_message,
            ],
          };
        });
        if (id !== activeId) selectConversation(id);
        void loadList();
      } catch (err) {
        setSendError({ text: question, message: errorText(err, "The copilot could not be reached") });
      } finally {
        setPending(null);
      }
    },
    [activeId, context, loadList, pending, selectConversation],
  );

  // Opened from a page with a question (?q=…): ask it once in a new conversation.
  useEffect(() => {
    const q = params.get("q");
    if (q && !autoAsked.current && !params.get("c")) {
      autoAsked.current = true;
      void ask(q);
    }
  }, [ask, params]);

  const retryAnswer = useCallback(async () => {
    if (!activeId || pending) return;
    setPending("Retrying the last question…");
    try {
      await copilotApi.retry(activeId);
      setConversation(await copilotApi.conversation(activeId));
    } catch (err) {
      setConvError(errorText(err, "Retry failed"));
    } finally {
      setPending(null);
    }
  }, [activeId, pending]);

  const suggestions = useMemo(() => suggestionsFor(context), [context]);
  const messages = conversation?.id === activeId ? conversation.message_list : [];
  const empty = !messages.length && !pending && !sendError;

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    void ask(input);
  };

  return (
    <div className="space-y-4">
      <div role="tablist" aria-label="Copilot" className="flex gap-1 overflow-x-auto border-b border-border">
        {TABS.map((t) => (
          <button
            key={t.id}
            role="tab"
            type="button"
            aria-selected={tab === t.id}
            onClick={() => setTab(t.id)}
            className={cn(
              "shrink-0 border-b-2 px-3 py-2 text-sm",
              tab === t.id ? "border-accent text-foreground" : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {t.label}
          </button>
        ))}
      </div>

      {tab === "maintenance" && <MaintenanceAssistPanel context={context} />}
      {tab === "usage" && <UsagePanel status={status} />}
      {tab === "chat" && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-[17rem_minmax(0,1fr)]">
          <ConversationList
            items={list}
            activeId={activeId}
            loading={listLoading}
            error={listError}
            onReload={loadList}
            onSelect={(id) => selectConversation(id)}
            onNew={() => {
              selectConversation(null);
              setContext({});
            }}
            onRename={async (id, title) => {
              await copilotApi.rename(id, title);
              await loadList();
              if (conversation?.id === id) setConversation({ ...conversation, title });
            }}
            onDelete={async (id) => {
              await copilotApi.remove(id);
              if (id === activeId) selectConversation(null);
              await loadList();
            }}
          />

          <section className="flex min-w-0 flex-col gap-3" aria-label="Conversation">
            <StatusBanner status={status} />
            {convError && (
              <p className="flex items-center gap-2 text-xs text-destructive">
                <AlertTriangle className="size-3.5" aria-hidden /> {convError}
                <Button size="sm" variant="outline" onClick={() => selectConversation(activeId)}>
                  Retry
                </Button>
              </p>
            )}
            {conversation && conversation.id === activeId && (
              <h2 className="truncate text-sm font-semibold">{conversation.title}</h2>
            )}

            {empty ? (
              <div className="rounded-lg border border-dashed border-border p-6 text-center">
                <Bot className="mx-auto size-6 text-accent" aria-hidden />
                <p className="mt-2 text-sm font-medium">Ask about your machines, sites and maintenance</p>
                <p className="mx-auto mt-1 max-w-lg text-xs text-muted-foreground">
                  Answers are built only from the records you can access — readings, predictions,
                  anomalies, alerts, incidents, work orders and analytics — and list their sources.
                  The copilot cannot control machinery or change records; it can draft a work order
                  for you to confirm.
                </p>
                <div className="mt-4 flex flex-wrap justify-center gap-2">
                  {suggestions.map((s) => (
                    <Button key={s.label} size="sm" variant="outline" onClick={() => void ask(s.question)} disabled={status?.enabled === false}>
                      {s.label}
                    </Button>
                  ))}
                </div>
              </div>
            ) : (
              <Thread
                messages={messages}
                pending={pending}
                sendError={sendError}
                onRetrySend={() => sendError && void ask(sendError.text)}
                onRetryAnswer={retryAnswer}
              />
            )}

            <form onSubmit={onSubmit} className="sticky bottom-0 space-y-1.5 rounded-lg border border-border bg-background/95 p-2 backdrop-blur">
              <ContextChip context={context} onClear={activeId ? undefined : () => setContext({})} />
              <div className="flex items-end gap-2">
                <label className="min-w-0 flex-1">
                  <span className="sr-only">Question</span>
                  <textarea
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        void ask(input);
                      }
                    }}
                    rows={2}
                    maxLength={4000}
                    placeholder="e.g. Which pumps need maintenance this week?"
                    className="w-full resize-none rounded-md border border-input bg-transparent px-2.5 py-1.5 text-sm outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50"
                    disabled={status?.enabled === false}
                  />
                </label>
                <Button type="submit" disabled={!input.trim() || Boolean(pending) || status?.enabled === false} aria-label="Send">
                  {pending ? <Loader2 className="animate-spin" aria-hidden /> : <SendHorizontal aria-hidden />}
                </Button>
              </div>
              <p className="text-[10px] text-muted-foreground">
                Check the linked sources before acting. Model predictions are estimates, not measurements.
              </p>
            </form>
          </section>
        </div>
      )}
    </div>
  );
}
