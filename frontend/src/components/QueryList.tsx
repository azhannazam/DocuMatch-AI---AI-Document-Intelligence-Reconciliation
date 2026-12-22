import type { ReactNode } from "react";
import { errorMessage } from "../api/client";
import { PAGE_SIZE } from "../api/hooks";
import { EmptyState } from "./EmptyState";
import { ErrorBanner } from "./ErrorBanner";
import { Loading } from "./Loading";
import { Pagination } from "./Pagination";

export type ListQuery<T> = {
  data: { items: T[]; total: number } | undefined;
  error: Error | null;
  refetch: () => unknown;
  isPlaceholderData: boolean;
};

type QueryListProps<T> = {
  /** Plural noun in lower case, such as "invoices". */
  what: string;
  query: ListQuery<T>;
  page: number;
  pageSize?: number;
  onPage: (page: number) => void;
  filtered: boolean;
  emptyTitle?: string;
  /** Why the list is empty and what to do, when no filter is set. */
  empty: ReactNode;
  children: (items: T[], stale: boolean) => ReactNode;
};

/** A paged list from the server with its loading, error and empty states. */
export function QueryList<T>(props: QueryListProps<T>) {
  const { what, query, page, pageSize = PAGE_SIZE, onPage, filtered, emptyTitle, empty } = props;
  const { data, error, refetch, isPlaceholderData } = query;
  return (
    <>
      {error && <ErrorBanner message={errorMessage(error)} onRetry={() => void refetch()} />}
      {!data && !error && <Loading label={`Loading ${what}…`} />}
      {data && data.items.length > 0 && props.children(data.items, isPlaceholderData)}
      {data?.items.length === 0 &&
        (filtered || page > 1 ? (
          <EmptyState title="Nothing matches">Change the search or the filters.</EmptyState>
        ) : (
          <EmptyState title={emptyTitle ?? `No ${what} yet`}>{empty}</EmptyState>
        ))}
      {data && <Pagination page={page} pageSize={pageSize} total={data.total} onPage={onPage} />}
    </>
  );
}
