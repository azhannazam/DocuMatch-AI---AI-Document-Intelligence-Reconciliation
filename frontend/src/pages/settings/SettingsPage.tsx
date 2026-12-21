import { PageHeader } from "../../components/Page";
import { usePermissions, useUser } from "../../components/userContext";
import { formatDateTime } from "../../lib/format";
import { roles } from "../../lib/labels";
import { UsersSection } from "./UsersSection";

export function SettingsPage() {
  const user = useUser();
  const can = usePermissions();
  return (
    <div className="flex flex-col gap-8">
      <PageHeader title="Settings" />
      <section aria-labelledby="account">
        <h2 id="account" className="mb-3 text-lg font-semibold">
          Your account
        </h2>
        <dl className="grid gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-4">
          {[
            ["Display name", user.display_name],
            ["Username", user.username],
            ["Role", roles[user.role].text],
            ["Account created", formatDateTime(user.created_at)],
          ].map(([label, value]) => (
            <div key={label} className="min-w-0">
              <dt className="text-sm text-muted">{label}</dt>
              <dd className="font-medium wrap-anywhere">{value}</dd>
            </div>
          ))}
        </dl>
        {!can.manageUsers && (
          <p className="mt-4 text-muted">
            {roles[user.role].description} To change your name, password or role, ask an admin.
          </p>
        )}
      </section>
      {can.manageUsers && <UsersSection />}
    </div>
  );
}
