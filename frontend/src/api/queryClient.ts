import { MutationCache, QueryCache, QueryClient } from "@tanstack/react-query";
import { ApiError, onUnauthorized } from "./client";
import { endSession, keys } from "./hooks";

export function createQueryClient(): QueryClient {
  // A failed connection anywhere updates the status dot at once instead of at its next check.
  const onError = (error: Error) => {
    if (error instanceof ApiError && error.status === 0) {
      void client.invalidateQueries({ queryKey: keys.health });
    }
  };
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({ onError }),
    mutationCache: new MutationCache({ onError }),
    defaultOptions: {
      queries: {
        // The server is on this computer or this network: being offline must not pause requests.
        networkMode: "always",
        staleTime: 5_000,
        // Try a dropped connection once more. A response from the server is final.
        retry: (count, error) => count < 1 && error instanceof ApiError && error.status === 0,
        retryDelay: 500,
      },
      mutations: { networkMode: "always" },
    },
  });
  client.setQueryDefaults(["auth"], { gcTime: Infinity, staleTime: 60_000 });

  onUnauthorized(() => {
    // Only a session that was active can expire; the first visit is simply "not signed in".
    if (client.getQueryData(keys.me)) endSession(client, "expired");
  });
  return client;
}
