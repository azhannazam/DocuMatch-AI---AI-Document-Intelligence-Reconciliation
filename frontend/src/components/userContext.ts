import { createContext, use } from "react";
import type { User } from "../api/types";
import { permissions } from "../lib/permissions";

export const UserContext = createContext<User | null>(null);

/** The signed-in user. Only for components inside RequireAuth. */
export function useUser(): User {
  const user = use(UserContext);
  if (!user) throw new Error("useUser needs a signed-in user");
  return user;
}

export const usePermissions = () => permissions(useUser());
