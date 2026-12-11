import { MutationCache, QueryCache, QueryClient } from "@tanstack/react-query";
import { ApiError } from "./client";

function shouldRetryRequest(failureCount: number, error: unknown): boolean {
  if (failureCount >= 2) return false;
  if (error instanceof ApiError) {
    return error.status >= 500;
  }
  return true;
}

export function createAppQueryClient({
  onUnauthorized,
}: {
  onUnauthorized: () => void;
}): QueryClient {
  const handleUnauthorized = (error: unknown) => {
    if (error instanceof ApiError && error.status === 401) {
      queryClient.clear();
      onUnauthorized();
    }
  };

  const queryClient = new QueryClient({
    queryCache: new QueryCache({
      onError: handleUnauthorized,
    }),
    mutationCache: new MutationCache({
      onError: handleUnauthorized,
    }),
    defaultOptions: {
      queries: {
        retry: shouldRetryRequest,
        staleTime: 10_000,
        refetchOnWindowFocus: false,
      },
      mutations: {
        retry: false,
      },
    },
  });

  return queryClient;
}
