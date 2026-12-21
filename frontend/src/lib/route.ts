import { useMatch, useParams } from "react-router";

function parseId(value: string | undefined): number | undefined {
  return value && /^[1-9]\d{0,14}$/.test(value) ? Number(value) : undefined;
}

/** The batch in the address, for pages under /batches/:id. */
export function useBatchIdParam(): number | undefined {
  return parseId(useParams().id);
}

/** The batch currently open, for the parts of the layout outside those pages. */
export function useCurrentBatch(): { id: number; section: string } | undefined {
  const match = useMatch("/batches/:id/*");
  const id = parseId(match?.params.id);
  return id === undefined ? undefined : { id, section: match?.params["*"] ?? "" };
}
