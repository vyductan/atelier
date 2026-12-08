import { CheckCircle2 } from "lucide-react";
import { useEffect, useState } from "react";

// Success feedback that does not block the window or move the layout.
// Errors still go through dialogs: those need reading.

const EVENT = "space-lens:toast";

export function toast(text: string) {
  window.dispatchEvent(new CustomEvent<string>(EVENT, { detail: text }));
}

type Item = { id: number; text: string };

export function Toaster() {
  const [items, setItems] = useState<Item[]>([]);

  useEffect(() => {
    let next = 0;
    const onToast = (e: Event) => {
      const id = ++next;
      setItems((cur) => [...cur.slice(-2), { id, text: (e as CustomEvent<string>).detail }]);
      window.setTimeout(() => setItems((cur) => cur.filter((i) => i.id !== id)), 3500);
    };
    window.addEventListener(EVENT, onToast);
    return () => window.removeEventListener(EVENT, onToast);
  }, []);

  return (
    <div className="pointer-events-none fixed right-4 bottom-4 z-50 flex flex-col items-end gap-2">
      {items.map((i) => (
        <div
          key={i.id}
          className="bg-foreground text-background animate-in fade-in slide-in-from-bottom-2 flex items-center gap-2 rounded-lg px-3 py-2 text-sm shadow-lg"
        >
          <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
          {i.text}
        </div>
      ))}
    </div>
  );
}
