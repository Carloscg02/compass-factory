import { createBrowserRouter, Navigate, type RouteObject } from "react-router";
import { AppShell } from "@/shell/AppShell";
import { LoginView } from "@/features/auth/LoginView";
import { RequireAuth } from "@/features/auth/RequireAuth";
import { AttentionView } from "@/features/attention/AttentionView";
import { BacklogView } from "@/features/backlog/BacklogView";
import { ChatView } from "@/features/chat/ChatView";
import { DiffTab } from "@/features/diff/DiffTab";
import { DiscoveryView } from "@/features/discovery/DiscoveryView";
import { EvidenceTab } from "@/features/evidence/EvidenceTab";
import { FactoryView } from "@/features/factory/FactoryView";
import { TaskDetailLayout } from "@/features/task/TaskDetailLayout";
import { ThreadTab } from "@/features/task/ThreadTab";

const kitchenEnabled = import.meta.env.DEV || import.meta.env.VITE_ENABLE_KITCHEN === "1";

const shellChildren: RouteObject[] = [
  {
    index: true,
    element: <AttentionView />,
  },
  {
    path: "backlog",
    element: <BacklogView />,
  },
  {
    path: "backlog/:itemId",
    element: <BacklogView />,
  },
  {
    path: "chat",
    element: <ChatView />,
  },
  {
    path: "chat/:threadId",
    element: <ChatView />,
  },
  {
    path: "discovery",
    element: <DiscoveryView />,
  },
  {
    path: "discovery/:sessionId",
    element: <DiscoveryView />,
  },
  {
    path: "factory",
    element: <FactoryView />,
  },
];

if (kitchenEnabled) {
  shellChildren.push({
    path: "_kitchen",
    HydrateFallback: () => null,
    lazy: async () => {
      const { KitchenView } = await import("@/features/kitchen/KitchenView");
      return { Component: KitchenView };
    },
  });
}

export const router = createBrowserRouter([
  {
    path: "/login",
    element: <LoginView />,
  },
  {
    element: <RequireAuth />,
    children: [
      {
        path: "/",
        element: <AppShell />,
        children: shellChildren,
      },
      {
        path: "/tasks/:taskId",
        element: <TaskDetailLayout />,
        children: [
          {
            index: true,
            element: <Navigate to="thread" replace />,
          },
          {
            path: "thread",
            element: <ThreadTab />,
          },
          {
            path: "diff",
            element: <DiffTab />,
          },
          {
            path: "evidence",
            element: <EvidenceTab />,
          },
        ],
      },
    ],
  },
]);
