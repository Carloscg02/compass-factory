import '@fontsource-variable/inter';
import '@fontsource-variable/jetbrains-mono';
import '@fontsource-variable/doto/full.css';
import './styles/app.css';
import { QueryClientProvider } from '@tanstack/react-query';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { RouterProvider } from 'react-router';
import { createAppQueryClient } from './api/queryClient.ts';
import { buildLoginPath } from './features/auth/redirect.ts';
import { router } from './router.tsx';
import { PwaUpdateBanner } from './shell/PwaUpdateBanner.tsx';

const queryClient = createAppQueryClient({
  onUnauthorized: () => {
    if (window.location.pathname !== '/login') {
      const target = buildLoginPath(window.location.pathname, window.location.search);
      void router.navigate(target, { replace: true });
    }
  },
});

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <PwaUpdateBanner />
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
);
