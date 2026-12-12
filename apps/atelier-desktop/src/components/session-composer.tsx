import { useEffect, useMemo, useRef, useState } from "react";
import { Loader2, Send } from "lucide-react";

import { skillsClient } from "../lib/skills-client";

interface SessionComposerProps {
  input: string;
  canSend: boolean;
  isLoading: boolean;
  placeholder?: string;
  onInputChange: (value: string) => void;
  onSend: () => void | Promise<void>;
}

const BASE_COMMANDS = [
  {
    name: "compact",
    description: "Compact the current session to save tokens",
  },
  { name: "clear", description: "Clear the session history" },
  { name: "export", description: "Export the session to markdown" },
  { name: "bug", description: "Report a bug" },
  { name: "feature", description: "Request a feature" },
  { name: "cost", description: "Show session cost" },
  { name: "help", description: "Show help" },
  { name: "init", description: "Initialize a new project" },
  { name: "login", description: "Log in to Claude" },
  { name: "logout", description: "Log out of Claude" },
  { name: "pr", description: "Extract pull request summary" },
  { name: "review", description: "Review a pull request" },
  { name: "terminal", description: "Open terminal" },
];

export function SessionComposer({
  input,
  canSend,
  isLoading,
  placeholder = "Message Claude... (Enter to send, Shift+Enter for newline)",
  onInputChange,
  onSend,
}: SessionComposerProps) {
  const [dismissedForInput, setDismissedForInput] = useState<string | null>(
    null,
  );
  const [dynamicCommands, setDynamicCommands] = useState<
    { name: string; description: string }[]
  >([]);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    let mounted = true;
    void skillsClient.getInstalledSkills().then((skills) => {
      if (mounted) {
        setDynamicCommands(
          skills.map((s) => ({
            name: s.name,
            description: `Tool: ${s.path.split("/").pop() || s.source || "Local Skill"}`,
          })),
        );
      }
    });
    return () => {
      mounted = false;
    };
  }, []);

  const availableCommands = useMemo(() => {
    return [...BASE_COMMANDS, ...dynamicCommands];
  }, [dynamicCommands]);

  // Command Menu Logic
  const trimmed = input.trimStart();
  const isCommandMode = trimmed.startsWith("/") && !trimmed.includes(" ");
  const commandPrefix = isCommandMode ? trimmed.substring(1).toLowerCase() : "";

  const filteredCommands = useMemo(() => {
    return availableCommands.filter((c) => c.name.startsWith(commandPrefix));
  }, [commandPrefix, availableCommands]);

  const isMenuDismissed = dismissedForInput === input;
  const showMenu =
    isCommandMode && filteredCommands.length > 0 && !isMenuDismissed;
  const [selection, setSelection] = useState<{ input: string; index: number }>({
    input,
    index: 0,
  });
  const selectedIndex = selection.input === input ? selection.index : 0;

  return (
    <div data-testid="session-composer" className="shrink-0 border-t px-3 py-3">
      <div className="relative flex items-end gap-2">
        {showMenu && (
          <div className="absolute bottom-full left-0 z-50 mb-2 w-full max-w-sm overflow-hidden rounded-md border bg-popover text-popover-foreground shadow-md">
            <div className="max-h-48 overflow-y-auto p-1">
              {filteredCommands.map((command, idx) => (
                <button
                  key={command.name}
                  type="button"
                  className={`flex w-full items-center justify-between rounded-sm px-2 py-1.5 text-left text-xs ${
                    idx === selectedIndex
                      ? "bg-accent text-accent-foreground"
                      : "hover:bg-accent/50 hover:text-accent-foreground"
                  }`}
                  onMouseEnter={() => setSelection({ input, index: idx })}
                  onClick={() => {
                    onInputChange(`/${command.name} `);
                    setDismissedForInput(input);
                    textareaRef.current?.focus();
                  }}
                >
                  <span className="flex-shrink-0 font-medium">
                    /{command.name}
                  </span>
                  <span className="ml-2 truncate text-[10px] text-muted-foreground">
                    {command.description}
                  </span>
                </button>
              ))}
            </div>
          </div>
        )}

        <textarea
          ref={textareaRef}
          value={input}
          onChange={(e) => onInputChange(e.target.value)}
          onKeyDown={(e) => {
            if (showMenu) {
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setSelection({
                  input,
                  index: (selectedIndex + 1) % filteredCommands.length,
                });
                return;
              }
              if (e.key === "ArrowUp") {
                e.preventDefault();
                setSelection({
                  input,
                  index:
                    (selectedIndex - 1 + filteredCommands.length) %
                    filteredCommands.length,
                });
                return;
              }
              if (e.key === "Enter" || e.key === "Tab") {
                e.preventDefault();
                const selected = filteredCommands[selectedIndex];
                if (selected) {
                  onInputChange(`/${selected.name} `);
                  setDismissedForInput(input);
                }
                return;
              }
              if (e.key === "Escape") {
                e.preventDefault();
                setDismissedForInput(input);
                return;
              }
            }

            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              void onSend();
            }
          }}
          placeholder={placeholder}
          rows={2}
          disabled={!canSend}
          className="flex-1 resize-none rounded-md border bg-background px-3 py-2 text-xs outline-none placeholder:text-muted-foreground focus:ring-1 focus:ring-ring disabled:opacity-50"
        />
        <button
          onClick={() => void onSend()}
          disabled={!input.trim() || !canSend}
          className="rounded-md bg-primary p-2 text-primary-foreground transition-colors hover:bg-primary/90 disabled:opacity-50"
        >
          {isLoading ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Send className="h-3.5 w-3.5" />
          )}
        </button>
      </div>
    </div>
  );
}
