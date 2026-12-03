import { Bot } from "lucide-react";
import Link from "next/link";

import { Button } from "@/components/ui/button";
import { copilotHref, type PageContext } from "@/lib/copilot";

/** Opens the copilot about the current record, optionally asking a question at once. */
export function AskCopilot({
  context,
  question,
  label = "Ask Copilot",
  size = "sm",
  variant = "outline",
}: {
  context: PageContext;
  question?: string;
  label?: string;
  size?: "sm" | "xs";
  variant?: "outline" | "ghost";
}) {
  return (
    <Button size={size} variant={variant} asChild>
      <Link href={copilotHref(context, question)} onClick={(e) => e.stopPropagation()}>
        <Bot aria-hidden />
        {label}
      </Link>
    </Button>
  );
}
