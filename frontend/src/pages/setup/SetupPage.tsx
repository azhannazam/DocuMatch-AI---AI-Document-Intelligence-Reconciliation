import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { useSetupAdmin } from "../../api/hooks";
import { AuthGate } from "../../components/AuthGate";
import { AuthLayout } from "../../components/AuthLayout";
import { Button } from "../../components/Button";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Input } from "../../components/Field";
import { applyServerError, displayName, password, username } from "../../lib/forms";

const schema = z
  .object({ display_name: displayName, username, password, confirm: z.string() })
  .refine((values) => values.password === values.confirm, {
    path: ["confirm"],
    message: "The passwords do not match.",
  });
type SetupForm = z.infer<typeof schema>;

export function SetupPage() {
  return (
    <AuthGate page="setup" signedInTo="/batches">
      <AuthLayout title="Set up DocuMatch">
        <SetupFormView />
      </AuthLayout>
    </AuthGate>
  );
}

function SetupFormView() {
  const setup = useSetupAdmin();
  const [formError, setFormError] = useState<string | null>(null);
  const { register, handleSubmit, setError, formState } = useForm<SetupForm>({
    resolver: zodResolver(schema),
    defaultValues: { display_name: "", username: "", password: "", confirm: "" },
  });
  const { errors } = formState;

  const submit = handleSubmit(async ({ display_name, username, password }) => {
    setFormError(null);
    try {
      await setup.mutateAsync({ display_name, username, password });
    } catch (error) {
      setFormError(applyServerError(error, setError, ["display_name", "username", "password"]));
    }
  });

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4">
      <p className="text-muted">
        Create the first account. It is an admin account, and can add other people later.
      </p>
      {formError && <ErrorBanner message={formError} />}
      <Input
        label="Display name"
        autoComplete="name"
        error={errors.display_name?.message}
        {...register("display_name")}
      />
      <Input
        label="Username"
        autoComplete="username"
        autoCapitalize="none"
        spellCheck={false}
        hint="You log in with this."
        error={errors.username?.message}
        {...register("username")}
      />
      <Input
        label="Password"
        type="password"
        autoComplete="new-password"
        hint="At least 10 characters. It cannot be recovered, so keep it somewhere safe."
        error={errors.password?.message}
        {...register("password")}
      />
      <Input
        label="Confirm password"
        type="password"
        autoComplete="new-password"
        error={errors.confirm?.message}
        {...register("confirm")}
      />
      <Button type="submit" variant="primary" busy={formState.isSubmitting} className="mt-1">
        Create admin account
      </Button>
    </form>
  );
}
