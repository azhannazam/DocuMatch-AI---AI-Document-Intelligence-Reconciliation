import { useMatch, useParams } from "react-router";

function parseId(value: string | undefined): number | undefined {
  return value && /^[1-9]\d{0,14}$/.test(value) ? Number(value) : undefined;
}

/** The number in the address, for pages under /batches/:id and /documents/:id. */
export function useIdParam(): number | undefined {
  return parseId(useParams().id);
}

/** The document in the address, for the parts of the layout outside its page. */
export function useDocumentInAddress(): number | undefined {
  return parseId(useMatch("/documents/:id/*")?.params.id);
}

/** The batch in the address, for the parts of the layout outside its pages. */
export function useBatchInAddress(): { id: number; section: string } | undefined {
  const match = useMatch("/batches/:id/*");
  const id = parseId(match?.params.id);
  return id === undefined ? undefined : { id, section: match?.params["*"] ?? "" };
}

/** The exception in the address, for the parts of the layout outside its page. */
export function useExceptionInAddress(): number | undefined {
  return parseId(useMatch("/exceptions/:id")?.params.id);
}
