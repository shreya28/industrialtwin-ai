/**
 * The existing Copilot (POST /copilot/conversations/...), on mobile. Answers come from the same
 * backend as the web app — grounded in records the user can see, with their sources listed.
 * Conversations are never cached on the device.
 */
import { router, useLocalSearchParams } from 'expo-router';
import { useMemo, useRef, useState } from 'react';
import { KeyboardAvoidingView, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';

import { Badge, Button, Card, Chip, ErrorView, LoadingView, textStyles } from '@/components/ui';
import { Colors, Radius, Spacing } from '@/constants/theme';
import { api, ApiError, describeError } from '@/lib/api';
import { contextFromParams, routeForSource, suggestions } from '@/lib/copilot';
import { formatDateTime, timeAgo } from '@/lib/format';
import { useOnline } from '@/lib/network';
import type { Conversation, ConversationDetail, CopilotContext, CopilotExchange, CopilotMessage, CopilotStatus } from '@/lib/types';
import { useResource } from '@/lib/use-resource';

export default function CopilotScreen() {
  const params = useLocalSearchParams<Record<string, string>>();
  const paramKey = JSON.stringify([params.machine_id, params.alert_id, params.incident_id, params.work_order_id]);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const context = useMemo(() => contextFromParams(params), [paramKey]);
  const label = typeof params.label === 'string' ? params.label.slice(0, 120) : null;
  const status = useResource<CopilotStatus>('/copilot/status');
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [showHistory, setShowHistory] = useState(false);

  // A new context (opened from another screen) starts a new conversation.
  const [seenKey, setSeenKey] = useState(paramKey);
  if (seenKey !== paramKey) {
    setSeenKey(paramKey);
    setConversationId(null);
    setShowHistory(false);
  }

  if (status.errorStatus === 503) {
    return <ErrorView message="The Copilot is turned off on this server." />;
  }
  if (showHistory) {
    return (
      <History
        onPick={(id) => {
          setConversationId(id);
          setShowHistory(false);
        }}
        onClose={() => setShowHistory(false)}
      />
    );
  }
  return (
    <Chat
      key={conversationId ?? `new-${paramKey}`}
      conversationId={conversationId}
      context={conversationId ? null : context}
      label={conversationId ? null : label}
      mode={status.data?.mode ?? null}
      onConversation={setConversationId}
      onNew={() => {
        setConversationId(null);
        if (context) router.setParams({ machine_id: undefined, alert_id: undefined, incident_id: undefined, work_order_id: undefined, label: undefined });
      }}
      onHistory={() => setShowHistory(true)}
    />
  );
}

type Pending = { question: string; error: string | null; retryAfter: number | null };

function Chat({
  conversationId,
  context,
  label,
  mode,
  onConversation,
  onNew,
  onHistory,
}: {
  conversationId: string | null;
  context: CopilotContext | null;
  label: string | null;
  mode: 'model' | 'grounded' | null;
  onConversation: (id: string) => void;
  onNew: () => void;
  onHistory: () => void;
}) {
  const online = useOnline();
  const existing = useResource<ConversationDetail>(conversationId ? `/copilot/conversations/${conversationId}` : null);
  // Messages added in this session; until then, what the server returned for the conversation.
  const [added, setAdded] = useState<CopilotMessage[] | null>(null);
  const messages = added ?? existing.data?.message_list ?? [];
  const setMessages = (fn: (m: CopilotMessage[]) => CopilotMessage[]) =>
    setAdded((prev) => fn(prev ?? existing.data?.message_list ?? []));
  const [convId, setConvId] = useState<string | null>(conversationId);
  const [input, setInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);
  const scroll = useRef<React.ComponentRef<typeof ScrollView>>(null);

  const ask = async (question: string) => {
    const q = question.trim();
    if (!q || busy) return;
    setBusy(true);
    setPending({ question: q, error: null, retryAfter: null });
    setInput('');
    try {
      let id = convId;
      if (!id) {
        const conv = await api<Conversation>('/copilot/conversations', {
          method: 'POST',
          body: { title: q.slice(0, 80), ...(context ? { context } : {}) },
        });
        id = conv.id;
        setConvId(id);
        onConversation(id);
      }
      const ex = await api<CopilotExchange>(`/copilot/conversations/${id}/messages`, {
        method: 'POST',
        body: { content: q, ...(context ? { context } : {}) },
        timeoutMs: 90_000,
      });
      setMessages((m) => [...m, ...(ex.user_message ? [ex.user_message] : []), ex.assistant_message]);
      setPending(null);
    } catch (err) {
      const retryAfter = err instanceof ApiError && err.status === 429 ? 60 : null;
      setPending({ question: q, error: describeError(err), retryAfter });
      setInput(q); // keep the question so it can be sent again
    } finally {
      setBusy(false);
      setTimeout(() => scroll.current?.scrollToEnd({ animated: true }), 50);
    }
  };

  const retry = async () => {
    if (!convId || busy) return;
    setBusy(true);
    try {
      const ex = await api<CopilotExchange>(`/copilot/conversations/${convId}/retry`, { method: 'POST', timeoutMs: 90_000 });
      setMessages((m) => {
        const lastUser = m.map((x) => x.role).lastIndexOf('user');
        return [...m.slice(0, lastUser + 1), ex.assistant_message];
      });
      setPending(null);
    } catch (err) {
      setPending({ question: '', error: describeError(err), retryAfter: null });
    } finally {
      setBusy(false);
    }
  };

  const last = messages[messages.length - 1];
  return (
    <KeyboardAvoidingView style={styles.flex} behavior={Platform.OS === 'ios' ? 'padding' : undefined} keyboardVerticalOffset={90}>
      <View style={styles.toolbar}>
        {mode ? (
          <Badge label={mode === 'model' ? 'AI model + records' : 'Grounded mode (records only)'} tone={mode === 'model' ? 'info' : 'neutral'} />
        ) : null}
        <View style={styles.toolbarButtons}>
          <Chip label="History" selected={false} onPress={onHistory} />
          <Chip label="New" selected={false} onPress={onNew} />
        </View>
      </View>
      <ScrollView ref={scroll} style={styles.flex} contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
        {label && context ? (
          <Card>
            <Text style={textStyles.muted}>Asking about</Text>
            <Text style={textStyles.strong}>{label}</Text>
          </Card>
        ) : null}
        {existing.loading && conversationId ? <LoadingView label="Loading conversation…" /> : null}
        {existing.error && !existing.data ? <ErrorView message={existing.error} onRetry={existing.reload} /> : null}
        {!messages.length && !pending && !conversationId ? (
          <View style={styles.suggestions}>
            <Text style={textStyles.muted}>Answers come from your plant records and list their sources. Try:</Text>
            {suggestions(context).map((s) => (
              <Button key={s} label={s} variant="secondary" onPress={() => void ask(s)} disabled={busy || !online} />
            ))}
          </View>
        ) : null}
        {messages.map((m) => (
          <MessageBubble key={m.id} m={m} />
        ))}
        {pending && !pending.error ? (
          <>
            <View style={[styles.bubble, styles.user]}>
              <Text style={textStyles.body}>{pending.question}</Text>
            </View>
            <LoadingView label="Looking through the records…" />
          </>
        ) : null}
        {pending?.error ? (
          <Card>
            <Text style={styles.error} accessibilityLiveRegion="assertive">
              {pending.retryAfter ? `${pending.error} You can ask again in about a minute.` : pending.error}
            </Text>
            {pending.question ? (
              <Button label="Send again" variant="secondary" onPress={() => void ask(pending.question)} disabled={busy} />
            ) : null}
          </Card>
        ) : null}
        {last?.role === 'assistant' && last.mode === 'error' && !busy ? (
          <Button label="Retry this answer" variant="secondary" onPress={() => void retry()} />
        ) : null}
      </ScrollView>
      <View style={styles.composer}>
        <TextInput
          value={input}
          onChangeText={setInput}
          placeholder={online ? 'Ask about machines, alerts or maintenance' : 'Offline — the Copilot needs a connection'}
          placeholderTextColor={Colors.textSecondary}
          style={styles.input}
          multiline
          maxLength={4000}
          editable={online}
          accessibilityLabel="Question for the Copilot"
        />
        <Button label="Ask" onPress={() => void ask(input)} busy={busy} disabled={!input.trim() || !online} style={styles.send} />
      </View>
    </KeyboardAvoidingView>
  );
}

function MessageBubble({ m }: { m: CopilotMessage }) {
  if (m.role === 'user') {
    return (
      <View style={[styles.bubble, styles.user]}>
        <Text style={textStyles.body} selectable>
          {m.content}
        </Text>
      </View>
    );
  }
  return (
    <View style={[styles.bubble, styles.assistant]}>
      <View style={styles.meta}>
        {m.mode === 'grounded' ? <Badge label="from records" /> : null}
        {m.mode === 'error' ? <Badge label="failed" tone="danger" /> : null}
        {m.withheld ? <Badge label="hidden" tone="warning" /> : null}
        <Text style={textStyles.mono}>{timeAgo(m.created_at)}</Text>
      </View>
      <Text style={textStyles.body} selectable>
        {m.content}
      </Text>
      {m.chart?.rows.length ? (
        <Text style={textStyles.muted}>
          {m.chart.title}: {m.chart.rows.length} points ({m.chart.unit}). Open the machine screen for the chart.
        </Text>
      ) : null}
      {m.warnings.map((w) => (
        <Text key={w} style={styles.warning}>
          {w}
        </Text>
      ))}
      {m.sources.length ? (
        <View style={styles.sources}>
          <Text style={textStyles.muted}>Sources</Text>
          {m.sources.map((s) => {
            const route = routeForSource(s);
            return (
              <Pressable
                key={`${s.type}:${s.id}`}
                disabled={!route}
                onPress={() => route && router.push(route as never)}
                accessibilityRole={route ? 'link' : 'text'}
                style={styles.source}>
                <Text style={[textStyles.mono, route ? { color: Colors.primary } : null]}>
                  {s.label}
                  {s.at ? ` · ${formatDateTime(s.at)}` : ''}
                </Text>
              </Pressable>
            );
          })}
        </View>
      ) : null}
    </View>
  );
}

function History({ onPick, onClose }: { onPick: (id: string) => void; onClose: () => void }) {
  const res = useResource<Conversation[]>('/copilot/conversations', { query: { limit: 30 } });
  return (
    <ScrollView style={styles.flex} contentContainerStyle={styles.content}>
      <Button label="Back to chat" variant="secondary" onPress={onClose} />
      {res.loading ? <LoadingView /> : null}
      {res.error ? <ErrorView message={res.error} onRetry={res.reload} /> : null}
      {res.data && !res.data.length ? <Text style={textStyles.muted}>No conversations yet.</Text> : null}
      {res.data?.map((c) => (
        <Pressable key={c.id} onPress={() => onPick(c.id)} accessibilityRole="button" accessibilityLabel={c.title}>
          <Card>
            <Text style={textStyles.strong} numberOfLines={2}>
              {c.title}
            </Text>
            <Text style={textStyles.mono}>
              {c.messages} messages · {timeAgo(c.last_message_at ?? c.updated_at)}
            </Text>
          </Card>
        </Pressable>
      ))}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  flex: { flex: 1, backgroundColor: Colors.background },
  toolbar: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingHorizontal: Spacing.three,
    paddingTop: Spacing.two,
    gap: Spacing.two,
  },
  toolbarButtons: { flexDirection: 'row', gap: Spacing.two, marginLeft: 'auto' },
  content: { padding: Spacing.three, gap: Spacing.three, paddingBottom: Spacing.five },
  suggestions: { gap: Spacing.two },
  bubble: { borderRadius: Radius.lg, padding: Spacing.three, gap: Spacing.two, maxWidth: '100%' },
  user: { backgroundColor: 'rgba(79, 156, 247, 0.16)', alignSelf: 'flex-end', marginLeft: Spacing.five },
  assistant: { backgroundColor: Colors.surface, borderWidth: 1, borderColor: Colors.border },
  meta: { flexDirection: 'row', gap: Spacing.two, alignItems: 'center' },
  sources: { gap: 4, borderTopWidth: StyleSheet.hairlineWidth, borderTopColor: Colors.border, paddingTop: Spacing.two },
  source: { minHeight: 28, justifyContent: 'center' },
  warning: { color: Colors.warning, fontSize: 13 },
  error: { color: Colors.danger, fontSize: 13 },
  composer: {
    flexDirection: 'row',
    gap: Spacing.two,
    padding: Spacing.two,
    borderTopWidth: 1,
    borderTopColor: Colors.border,
    backgroundColor: Colors.surface,
    alignItems: 'flex-end',
  },
  input: {
    flex: 1,
    minHeight: 44,
    maxHeight: 120,
    borderWidth: 1,
    borderColor: Colors.border,
    borderRadius: Radius.md,
    paddingHorizontal: Spacing.two,
    paddingVertical: 10,
    color: Colors.text,
    backgroundColor: Colors.background,
    fontSize: 15,
  },
  send: { minWidth: 72 },
});
