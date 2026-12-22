import {
  ChartColumn,
  FileDown,
  FileUp,
  ScrollText,
  Files,
  FolderOpen,
  GitCompareArrows,
  LayoutList,
  Settings,
  Flag,
  Table2,
  type LucideIcon,
} from "lucide-react";
import { useBatch, useDocument } from "../api/hooks";
import { useException } from "../api/review";
import { useBatchInAddress, useDocumentInAddress, useExceptionInAddress } from "../lib/route";
import { usePermissions } from "./userContext";

export type NavItem = {
  to: string;
  label: string;
  icon: LucideIcon;
  end?: boolean;
  /** Marks the item although the open page has another address. */
  contains?: boolean;
  /** On phones the item is in the tab bar at the bottom instead of the bar under the top. */
  bottom?: boolean;
};

export const batchesItem: NavItem = { to: "/batches", label: "Batches", icon: LayoutList };
export const evaluationItem: NavItem = {
  to: "/evaluation",
  label: "Evaluation",
  icon: ChartColumn,
};
export const auditItem: NavItem = { to: "/audit", label: "Audit", icon: ScrollText };
export const settingsItem: NavItem = { to: "/settings", label: "Settings", icon: Settings };
/** Places outside the batches, after them in the sidebar and under "More" on phones. */
export const otherItems: NavItem[] = [evaluationItem, auditItem, settingsItem];

/** The open batch: the one in the address, or the one that the open document belongs to. */
export function useCurrentBatch(): { id: number; section: string } | undefined {
  const batch = useBatchInAddress();
  const documentId = useDocumentInAddress();
  const exceptionId = useExceptionInAddress();
  const { data: document } = useDocument(documentId);
  const { data: exception } = useException(exceptionId);
  if (batch) return batch;
  if (exception) return { id: exception.batch_id, section: "exceptions" };
  return document && { id: document.batch_id, section: "documents" };
}

/** Pages of the open batch that this user can use. */
export function useBatchNavigation(): { name: string; items: NavItem[] } | null {
  const current = useCurrentBatch();
  const inDocument = useDocumentInAddress() !== undefined;
  const inException = useExceptionInAddress() !== undefined;
  const can = usePermissions();
  const { data: batch } = useBatch(current?.id);
  if (!batch) return null;

  const base = `/batches/${batch.id}`;
  const items: NavItem[] = [
    { to: base, label: "Overview", icon: FolderOpen, end: true },
    { to: `${base}/documents`, label: "Documents", icon: Files, contains: inDocument },
    { to: `${base}/data`, label: "Data", icon: Table2 },
    {
      to: `${base}/reconciliation`,
      label: "Reconciliation",
      icon: GitCompareArrows,
      contains: current?.section.startsWith("match/") === true,
      bottom: true,
    },
    {
      to: `${base}/exceptions`,
      label: "Exceptions",
      icon: Flag,
      contains: inException,
      bottom: true,
    },
  ];
  if (can.batch(batch).change) {
    items.push({ to: `${base}/upload`, label: "Upload", icon: FileUp });
  }
  items.push({ to: `${base}/exports`, label: "Exports", icon: FileDown });
  return { name: batch.name, items };
}
