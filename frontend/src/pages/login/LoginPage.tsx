import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { useSearchParams } from "react-router";
import { z } from "zod";
import { ApiError } from "../../api/client";
import { keys, useLogin, type SessionEnd } from "../../api/hooks";
import { AuthGate } from "../../components/AuthGate";
import { AuthLayout } from "../../components/AuthLayout";
import { Button } from "../../components/Button";
import { ErrorBanner } from "../../components/ErrorBanner";
import { Input } from "../../components/Field";
import { Notice } from "../../components/Notice";
import { useCountdown } from "../../hooks/useCountdown";
import { formatWait } from "../../lib/format";
import { applyServerError } from "../../lib/forms";
import { safeNext } from "../../lib/redirect";

const schema = z.object({
  username: z.string().trim().min(1, "Enter your username."),
  password: z.string().min(1, "Enter your password."),
});
type LoginForm = z.infer<typeof schema>;

export function LoginPage() {
  const [params] = useSearchParams();
  return (
    <AuthGate page="login" signedInTo={safeNext(params.get("next"))}>
      <AuthLayout title="Log in">
        <LoginFormView />
      </AuthLayout>
    </AuthGate>
  );
}

function LoginFormView() {
  const login = useLogin();
  const expired =
    useQueryClient().getQueryData<SessionEnd>(keys.sessionEnd) === "expired" && !login.isError;
  const [formError, setFormError] = useState<string | null>(null);
  const [secondsLeft, startCountdown] = useCountdown();
  const [lockedName, setLockedName] = useState("");
  const { register, handleSubmit, setError, setFocus, resetField, control, formState } =
    useForm<LoginForm>({
      resolver: zodResolver(schema),
      defaultValues: { username: "", password: "" },
    });

  const username = useWatch({ control, name: "username" });
  // A lockout applies to one username, so another person can still log in on this device.
  const locked = secondsLeft > 0 && username.trim().toLowerCase() === lockedName.toLowerCase();

  const submit = handleSubmit(async (values) => {
    setFormError(null);
    try {
      await login.mutateAsync(values);
    } catch (error) {
      setFormError(applyServerError(error, setError, ["username", "password"]));
      if (!(error instanceof ApiError)) return;
      if (error.code === "RATE_LIMITED" && error.retryAfter) {
        setLockedName(values.username);
        startCountdown(error.retryAfter);
      }
      if (error.code === "INVALID_CREDENTIALS") {
        resetField("password");
        setFocus("password");
      }
    }
  });

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4">
      {expired && <Notice>Your session has ended. Log in to continue where you left off.</Notice>}
      {formError && <ErrorBanner message={formError} />}
      {locked && <p>You can try again in {formatWait(secondsLeft)}.</p>}
      <Input
        label="Username"
        autoComplete="username"
        autoCapitalize="none"
        spellCheck={false}
        error={formState.errors.username?.message}
        {...register("username")}
      />
      <Input
        label="Password"
        type="password"
        autoComplete="current-password"
        error={formState.errors.password?.message}
        {...register("password")}
      />
      <Button
        type="submit"
        variant="primary"
        busy={formState.isSubmitting}
        disabled={locked}
        className="mt-1"
      >
        Log in
      </Button>
    </form>
  );
}
