import { useEffect, useState, type ReactNode } from "react";
import { Input } from "./Field";

/** Holds the search field and filters above a list. */
export function FilterBar({ children }: { children: ReactNode }) {
  return (
    <div role="search" className="grid grid-cols-2 items-end gap-3 md:flex md:flex-wrap">
      {children}
    </div>
  );
}

type SearchFieldProps = { label: string; value: string; onSearch: (value: string) => void };

/** Search text that is applied shortly after typing stops. */
export function SearchField({ label, value, onSearch }: SearchFieldProps) {
  const [text, setText] = useState(value);
  const [sent, setSent] = useState(value);
  const [seen, setSeen] = useState(value);

  // Follow outside changes such as Back or "Clear filters", but not the echo of our own search:
  // the user may have typed more since.
  if (value !== seen) {
    setSeen(value);
    if (value !== sent) {
      setSent(value);
      setText(value);
    }
  }

  useEffect(() => {
    const query = text.trim();
    if (query === sent) return;
    const timer = setTimeout(() => {
      setSent(query);
      onSearch(query);
    }, 300);
    return () => clearTimeout(timer);
  }, [text, sent, onSearch]);

  return (
    <Input
      type="search"
      label={label}
      value={text}
      maxLength={200}
      onChange={(event) => setText(event.target.value)}
      className="col-span-2 md:w-48 lg:w-64"
    />
  );
}
