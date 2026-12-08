import { ChevronRight, Folder, FolderGit2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { formatBytes } from "../lib/format-bytes";
import type { GarbageTreeNode } from "./group-garbage";
import { relativeToRoot } from "./group-garbage";

const INDENT = 16;

function TriCheckbox({
  checked,
  indeterminate,
  onChange,
}: {
  checked: boolean;
  indeterminate: boolean;
  onChange: () => void;
}) {
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = indeterminate;
  }, [indeterminate]);
  return (
    <input
      ref={ref}
      type="checkbox"
      checked={checked}
      onChange={onChange}
      onClick={(e) => e.stopPropagation()}
      className="h-3.5 w-3.5 shrink-0 cursor-pointer"
    />
  );
}

type Props = {
  nodes: GarbageTreeNode[];
  checked: Set<string>;
  onCheckedChange: (next: Set<string>) => void;
};

export function GarbageTree({ nodes, checked, onCheckedChange }: Props) {
  // Paths the user flipped away from their default: top level starts open,
  // deeper levels start closed. Works for data that arrives after mount too.
  const [toggled, setToggled] = useState<Set<string>>(new Set());

  const toggleExpanded = (path: string) => {
    const next = new Set(toggled);
    if (next.has(path)) next.delete(path);
    else next.add(path);
    setToggled(next);
  };

  const togglePaths = (paths: string[]) => {
    const next = new Set(checked);
    const allOn = paths.every((p) => checked.has(p));
    for (const p of paths) {
      if (allOn) next.delete(p);
      else next.add(p);
    }
    onCheckedChange(next);
  };

  const renderNode = (node: GarbageTreeNode, depth: number) => {
    const selected = node.allPaths.filter((p) => checked.has(p)).length;
    const total = node.allPaths.length;
    const isOpen = depth === 0 ? !toggled.has(node.path) : toggled.has(node.path);
    const Icon = node.group ? FolderGit2 : Folder;
    return (
      <div key={node.path}>
        <div
          className="hover:bg-muted/50 flex cursor-pointer items-center gap-2 py-1.5 pr-3"
          style={{ paddingLeft: 12 + depth * INDENT }}
          onClick={() => toggleExpanded(node.path)}
          title={node.path}
        >
          <ChevronRight
            className={`text-muted-foreground h-3.5 w-3.5 shrink-0 transition-transform ${isOpen ? "rotate-90" : ""}`}
          />
          <TriCheckbox
            checked={selected === total}
            indeterminate={selected > 0 && selected < total}
            onChange={() => togglePaths(node.allPaths)}
          />
          <Icon
            className={`h-3.5 w-3.5 shrink-0 ${node.group ? "text-primary" : "text-muted-foreground"}`}
          />
          <span
            className={`min-w-0 flex-1 truncate text-sm ${node.group ? "text-foreground font-medium" : "text-muted-foreground"}`}
          >
            {node.name}
          </span>
          <span className="text-muted-foreground shrink-0 text-[11px]">
            {selected > 0 ? `${selected}/` : ""}
            {total}
          </span>
          <span className="w-20 shrink-0 text-right font-mono text-xs font-medium whitespace-nowrap">
            {formatBytes(node.size)}
          </span>
        </div>

        {isOpen && (
          <>
            {node.group?.items.map((item) => (
              <label
                key={item.path}
                className="bg-muted/20 hover:bg-muted/50 flex cursor-pointer items-center gap-2 py-1 pr-3"
                style={{ paddingLeft: 12 + (depth + 1) * INDENT + 22 }}
                title={item.path}
              >
                <input
                  type="checkbox"
                  checked={checked.has(item.path)}
                  onChange={() => togglePaths([item.path])}
                  className="h-3.5 w-3.5 shrink-0 cursor-pointer"
                />
                <span className="text-foreground min-w-0 flex-1 truncate font-mono text-xs">
                  {relativeToRoot(item)}
                </span>
                <span className="text-muted-foreground bg-background shrink-0 rounded border px-1 text-[10px]">
                  {item.project_type}
                </span>
                <span className="text-muted-foreground w-20 shrink-0 text-right font-mono text-xs whitespace-nowrap">
                  {formatBytes(item.size)}
                </span>
              </label>
            ))}
            {node.children.map((c) => renderNode(c, depth + 1))}
          </>
        )}
      </div>
    );
  };

  return <div className="divide-border/50 divide-y">{nodes.map((n) => renderNode(n, 0))}</div>;
}
