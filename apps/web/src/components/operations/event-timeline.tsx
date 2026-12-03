"use client";

import { useState } from "react";

import { ErrorNote, TextArea, useAction } from "@/components/operations/shared";
import { Button } from "@/components/ui/button";
import { eventText, formatDate, type TimelineEvent } from "@/lib/operations";

/** Investigation / maintenance history: every change, note and assignment, oldest first. */
export function EventTimeline({
  events,
  onNote,
  canNote,
}: {
  events: TimelineEvent[];
  onNote?: (note: string) => Promise<unknown>;
  canNote: boolean;
}) {
  const [note, setNote] = useState("");
  const { busy, error, run } = useAction();
  return (
    <div className="space-y-3">
      <ol className="relative space-y-3 border-l border-border pl-4">
        {events.map((e) => (
          <li key={e.id} className="relative">
            <span
              className="absolute -left-[21px] top-1 size-2.5 rounded-full border-2 border-background bg-primary"
              aria-hidden
            />
            <p className="text-xs">
              <span className="font-medium">{eventText(e)}</span>
              <span className="text-muted-foreground">
                {" "}
                · {e.actor ? e.actor.name : "System"} · {formatDate(e.at)}
              </span>
            </p>
            {e.note && <p className="mt-0.5 whitespace-pre-line text-xs text-muted-foreground">{e.note}</p>}
          </li>
        ))}
      </ol>
      {canNote && onNote && (
        <form
          className="space-y-2"
          onSubmit={async (ev) => {
            ev.preventDefault();
            if ((await run(() => onNote(note.trim()))) !== undefined) setNote("");
          }}
        >
          <TextArea
            aria-label="Add a note"
            placeholder="Add a finding, measurement or update…"
            maxLength={5000}
            value={note}
            onChange={(e) => setNote(e.target.value)}
            className="w-full"
          />
          <Button size="sm" type="submit" disabled={busy || !note.trim()}>
            Add note
          </Button>
          <ErrorNote error={error} />
        </form>
      )}
    </div>
  );
}
