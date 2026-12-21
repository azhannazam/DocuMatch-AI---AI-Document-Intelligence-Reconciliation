import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { useCreateUser, useUpdateUser } from "../../api/hooks";
import type { User } from "../../api/types";
import { Input, Select } from "../../components/Field";
import { FormDialog } from "../../components/FormDialog";
import { useToast } from "../../components/toastContext";
import { useUser } from "../../components/userContext";
import { applyServerError, displayName, password, username } from "../../lib/forms";
import { entries, roles } from "../../lib/labels";

const role = z.enum(["admin", "reviewer", "viewer"]);

const roleOptions = entries(roles).map(([value, { text }]) => (
  <option key={value} value={value}>
    {text}
  </option>
));

const addSchema = z.object({ display_name: displayName, username, role, password });

export function AddUserDialog({ onClose }: { onClose: () => void }) {
  const create = useCreateUser();
  const toast = useToast();
  const [formError, setFormError] = useState<string | null>(null);
  const { register, handleSubmit, setError, watch, formState } = useForm<z.infer<typeof addSchema>>(
    {
      resolver: zodResolver(addSchema),
      defaultValues: { display_name: "", username: "", role: "reviewer", password: "" },
    },
  );
  const { errors, isSubmitting } = formState;

  const submit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      const user = await create.mutateAsync(values);
      toast(`${user.display_name} can now log in`);
      onClose();
    } catch (error) {
      setFormError(
        applyServerError(error, setError, ["display_name", "username", "role", "password"]),
      );
    }
  });

  return (
    <FormDialog
      title="Add user"
      submitLabel="Add user"
      busy={isSubmitting}
      error={formError}
      onSubmit={() => void submit()}
      onClose={onClose}
    >
      <Input
        label="Display name"
        autoComplete="off"
        error={errors.display_name?.message}
        {...register("display_name")}
      />
      <Input
        label="Username"
        autoComplete="off"
        autoCapitalize="none"
        spellCheck={false}
        error={errors.username?.message}
        {...register("username")}
      />
      <Select
        label="Role"
        // eslint-disable-next-line react-hooks/incompatible-library -- only this hint depends on it
        hint={roles[watch("role")].description}
        error={errors.role?.message}
        {...register("role")}
      >
        {roleOptions}
      </Select>
      <Input
        label="Password"
        type="password"
        autoComplete="new-password"
        hint="At least 10 characters. Tell the person what it is; it is not shown again."
        error={errors.password?.message}
        {...register("password")}
      />
    </FormDialog>
  );
}

const editSchema = z.object({ display_name: displayName, role });

export function EditUserDialog({ user, onClose }: { user: User; onClose: () => void }) {
  const isSelf = useUser().id === user.id;
  const update = useUpdateUser();
  const toast = useToast();
  const [formError, setFormError] = useState<string | null>(null);
  const { register, handleSubmit, setError, formState } = useForm<z.infer<typeof editSchema>>({
    resolver: zodResolver(editSchema),
    defaultValues: { display_name: user.display_name, role: user.role },
  });
  const { errors, isSubmitting } = formState;

  const submit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      await update.mutateAsync({ id: user.id, ...values });
      toast("User saved");
      onClose();
    } catch (error) {
      setFormError(applyServerError(error, setError, ["display_name", "role"]));
    }
  });

  return (
    <FormDialog
      title={`Edit ${user.username}`}
      submitLabel="Save changes"
      busy={isSubmitting}
      error={formError}
      onSubmit={() => void submit()}
      onClose={onClose}
    >
      <Input
        label="Display name"
        autoComplete="off"
        error={errors.display_name?.message}
        {...register("display_name")}
      />
      <Select
        label="Role"
        hint={isSelf ? "This is your own account. A lower role takes effect at once." : undefined}
        error={errors.role?.message}
        {...register("role")}
      >
        {roleOptions}
      </Select>
    </FormDialog>
  );
}

const passwordSchema = z.object({ password });

export function ResetPasswordDialog({ user, onClose }: { user: User; onClose: () => void }) {
  const isSelf = useUser().id === user.id;
  const update = useUpdateUser();
  const toast = useToast();
  const [formError, setFormError] = useState<string | null>(null);
  const { register, handleSubmit, setError, formState } = useForm<z.infer<typeof passwordSchema>>({
    resolver: zodResolver(passwordSchema),
    defaultValues: { password: "" },
  });

  const submit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      await update.mutateAsync({ id: user.id, ...values });
      toast("Password changed");
      onClose();
    } catch (error) {
      setFormError(applyServerError(error, setError, ["password"]));
    }
  });

  return (
    <FormDialog
      title={`Reset password of ${user.display_name}`}
      submitLabel="Reset password"
      busy={formState.isSubmitting}
      error={formError}
      onSubmit={() => void submit()}
      onClose={onClose}
    >
      <p>
        {isSelf
          ? "This is your own account. You stay logged in here and are logged out everywhere else."
          : "They will be logged out everywhere and need the new password to log in."}
      </p>
      <Input
        label="New password"
        type="password"
        autoComplete="new-password"
        hint="At least 10 characters."
        error={formState.errors.password?.message}
        {...register("password")}
      />
    </FormDialog>
  );
}
