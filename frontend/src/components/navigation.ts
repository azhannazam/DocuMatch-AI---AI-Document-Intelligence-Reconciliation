import {
  FileUp,
  Files,
  FolderOpen,
  LayoutList,
  Settings,
  Table2,
  type LucideIcon,
} from "lucide-react";
import { useBatch, useDocument } from "../api/hooks";
import { useBatchInAddress, useDocumentInAddress } from "../lib/route";
import { usePermissions } from "./userContext";

export type NavItem = {
  to: string;
  label: string;
  icon: LucideIcon;
  end?: boolean;
  /** Marks the item although the open page has another address. */
  contains?: boolean;
};

export const batchesItem: NavItem = { to: "/batches", label: "Batches", icon: LayoutList };
export const settingsItem: NavItem = { to: "/settings", label: "Settings", icon: Settings };

/** The open batch: the one in the address, or the one that the open document belongs to. */
export function useCurrentBatch(): { id: number; section: string } | undefined {
  const batch = useBatchInAddress();
  const documentId = useDocumentInAddress();
  const { data: document } = useDocument(documentId);
  if (batch) return batch;
  return document && { id: document.batch_id, section: "documents" };
}

/** Pages of the open batch that this user can use. */
export function useBatchNavigation(): { name: string; items: NavItem[] } | null {
  const current = useCurrentBatch();
  const inDocument = useDocumentInAddress() !== undefined;
  const can = usePermissions();
  const { data: batch } = useBatch(current?.id);
  if (!batch) return null;

  const base = `/batches/${batch.id}`;
  const items: NavItem[] = [
    { to: base, label: "Overview", icon: FolderOpen, end: true },
    { to: `${base}/documents`, label: "Documents", icon: Files, contains: inDocument },
    { to: `${base}/data`, label: "Data", icon: Table2 },
  ];
  if (can.batch(batch).change) {
    items.push({ to: `${base}/upload`, label: "Upload", icon: FileUp });
  }
  return { name: batch.name, items };
}
