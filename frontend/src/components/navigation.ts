import { FileUp, Files, FolderOpen, LayoutList, Settings, type LucideIcon } from "lucide-react";
import { useBatch } from "../api/hooks";
import { useCurrentBatch } from "../lib/route";
import { usePermissions } from "./userContext";

export type NavItem = { to: string; label: string; icon: LucideIcon; end?: boolean };

export const batchesItem: NavItem = { to: "/batches", label: "Batches", icon: LayoutList };
export const settingsItem: NavItem = { to: "/settings", label: "Settings", icon: Settings };

/** Pages of the open batch that this user can use. */
export function useBatchNavigation(): { name: string; items: NavItem[] } | null {
  const current = useCurrentBatch();
  const can = usePermissions();
  const { data: batch } = useBatch(current?.id);
  if (!batch) return null;

  const base = `/batches/${batch.id}`;
  const items: NavItem[] = [
    { to: base, label: "Overview", icon: FolderOpen, end: true },
    { to: `${base}/documents`, label: "Documents", icon: Files },
  ];
  if (can.batch(batch).change) {
    items.push({ to: `${base}/upload`, label: "Upload", icon: FileUp });
  }
  return { name: batch.name, items };
}
