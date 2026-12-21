import { KeyRound, Pencil, Plus, UserCheck, UserX } from "lucide-react";
import { useState } from "react";
import { errorMessage } from "../../api/client";
import { PAGE_SIZE, useUpdateUser, useUsers } from "../../api/hooks";
import type { User } from "../../api/types";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DataTable, type Column } from "../../components/DataTable";
import { EmptyState } from "../../components/EmptyState";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Loading } from "../../components/Loading";
import { PrimaryAction } from "../../components/Page";
import { Pagination } from "../../components/Pagination";
import { RowAction } from "../../components/RowAction";
import { StatusChip } from "../../components/StatusChip";
import { useToast } from "../../components/toastContext";
import { useUser } from "../../components/userContext";
import { useListParams } from "../../hooks/useListParams";
import { formatDateTime } from "../../lib/format";
import { roles } from "../../lib/labels";
import { AddUserDialog, EditUserDialog, ResetPasswordDialog } from "./UserDialogs";

const columns: Column<User>[] = [
  {
    header: "Name",
    card: "title",
    cell: (user) => (
      <>
        <span className="font-medium wrap-anywhere">{user.display_name}</span>
        <span className="block text-sm font-normal wrap-anywhere text-muted">{user.username}</span>
      </>
    ),
  },
  { header: "Role", cell: (user) => roles[user.role].text },
  {
    header: "Status",
    card: "corner",
    cell: (user) =>
      user.is_active ? (
        <StatusChip tone="ok">Active</StatusChip>
      ) : (
        <StatusChip tone="neutral">Inactive</StatusChip>
      ),
  },
  {
    header: "Last login",
    cell: (user) => (user.last_login_at ? formatDateTime(user.last_login_at) : "Never"),
  },
];

type OpenDialog = { kind: "edit" | "password" | "active"; user: User } | { kind: "add" } | null;

export function UsersSection() {
  const me = useUser();
  const { page, setPage } = useListParams();
  const { data, error, refetch, isPlaceholderData } = useUsers(page);
  const [dialog, setDialog] = useState<OpenDialog>(null);
  const close = () => setDialog(null);

  return (
    <section aria-labelledby="users" className="flex flex-col gap-3">
      <div className="flex items-center justify-between gap-4">
        <h2 id="users" className="text-lg font-semibold">
          Users
        </h2>
        <PrimaryAction>
          <Button variant="primary" onClick={() => setDialog({ kind: "add" })}>
            <Plus aria-hidden className="size-4" />
            Add user
          </Button>
        </PrimaryAction>
      </div>

      {error && <ErrorBanner message={errorMessage(error)} onRetry={() => void refetch()} />}
      {!data && !error && <Loading label="Loading users…" />}
      {data?.items.length === 0 && <EmptyState title="No users on this page" />}
      {data && data.items.length > 0 && (
        <DataTable
          caption="Users"
          columns={columns}
          rows={data.items}
          rowKey={(user) => user.id}
          stale={isPlaceholderData}
          actions={(user) => (
            <>
              <RowAction
                icon={Pencil}
                label="Edit"
                subject={user.display_name}
                onClick={() => setDialog({ kind: "edit", user })}
              />
              <RowAction
                icon={KeyRound}
                label="Reset password"
                subject={`of ${user.display_name}`}
                onClick={() => setDialog({ kind: "password", user })}
              />
              {user.id !== me.id && (
                <RowAction
                  icon={user.is_active ? UserX : UserCheck}
                  label={user.is_active ? "Deactivate" : "Activate"}
                  subject={user.display_name}
                  onClick={() => setDialog({ kind: "active", user })}
                />
              )}
            </>
          )}
        />
      )}
      {data && <Pagination page={page} pageSize={PAGE_SIZE} total={data.total} onPage={setPage} />}

      {dialog?.kind === "add" && <AddUserDialog onClose={close} />}
      {dialog?.kind === "edit" && <EditUserDialog user={dialog.user} onClose={close} />}
      {dialog?.kind === "password" && <ResetPasswordDialog user={dialog.user} onClose={close} />}
      {dialog?.kind === "active" && <ActiveDialog user={dialog.user} onClose={close} />}
    </section>
  );
}

function ActiveDialog({ user, onClose }: { user: User; onClose: () => void }) {
  const update = useUpdateUser();
  const toast = useToast();
  const turnOff = user.is_active;
  return (
    <ConfirmDialog
      title={`${turnOff ? "Deactivate" : "Activate"} ${user.display_name}?`}
      confirmLabel={turnOff ? "Deactivate" : "Activate"}
      danger={turnOff}
      busy={update.isPending}
      error={update.error}
      onClose={onClose}
      onConfirm={() =>
        update.mutate(
          { id: user.id, is_active: !turnOff },
          {
            onSuccess: () => {
              toast(`${user.display_name} is now ${turnOff ? "inactive" : "active"}`);
              onClose();
            },
          },
        )
      }
    >
      <p>
        {turnOff
          ? "They are logged out at once and cannot log in. Their work stays, and you can activate them again."
          : "They can log in again with their existing password and role."}
      </p>
    </ConfirmDialog>
  );
}
