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

type FilterFieldProps = {
  label: string;
  value: string;
  onSearch: (value: string) => void;
  type?: "search" | "text" | "date";
  /** Why the text cannot be used, or null. Text with a problem is not applied. */
  check?: (text: string) => string | null;
  inputMode?: "decimal" | "numeric";
  hint?: string;
  className?: string;
};

/** A filter that is applied shortly after typing stops. */
export function FilterField(props: FilterFieldProps) {
  const { label, value, onSearch, type = "search", check, inputMode, hint, className } = props;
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

  const query = text.trim();
  const problem = check?.(query) ?? null;
  useEffect(() => {
    if (query === sent || problem) return;
    const timer = setTimeout(() => {
      setSent(query);
      onSearch(query);
    }, 300);
    return () => clearTimeout(timer);
  }, [query, sent, problem, onSearch]);

  return (
    <Input
      type={type}
      label={label}
      value={text}
      maxLength={200}
      inputMode={inputMode}
      hint={hint}
      error={problem ?? undefined}
      onChange={(event) => setText(event.target.value)}
      className={className}
    />
  );
}

type SearchFieldProps = { label: string; value: string; onSearch: (value: string) => void };

/** Search text that is applied shortly after typing stops. */
export function SearchField(props: SearchFieldProps) {
  return <FilterField {...props} className="col-span-2 md:w-48 lg:w-64" />;
}
