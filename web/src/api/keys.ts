import type {
  BacklogListFilters,
  DiscoverySessionFilters,
  MetricsFilters,
  TaskListFilters,
} from "./types";

export const queryKeys = {
  session: ["session"] as const,
  meta: ["meta"] as const,
  metricsRoot: ["metrics"] as const,
  metrics: (filters?: MetricsFilters) => ["metrics", filters ?? {}] as const,
  tasksRoot: ["tasks"] as const,
  tasks: (filters?: TaskListFilters) => ["tasks", filters ?? {}] as const,
  task: (taskId: string) => ["task", taskId] as const,
  retryPlan: (taskId: string) => ["task", taskId, "retry-plan"] as const,
  stepOutput: (taskId: string, stepId: number) =>
    ["task", taskId, "step-output", stepId] as const,
  diff: (taskId: string) => ["diff", taskId] as const,
  artifacts: (taskId: string) => ["artifacts", taskId] as const,
  discoveryRoot: ["discovery"] as const,
  discoveryList: (filters?: DiscoverySessionFilters) => ["discovery", "list", filters ?? {}] as const,
  discovery: (sessionId: string) => ["discovery", sessionId] as const,
  backlogRoot: ["backlog"] as const,
  backlogList: (filters?: BacklogListFilters) => ["backlog", "list", filters ?? {}] as const,
  // Under the backlog: whatever refreshes one refreshes the other.
  botProposals: ["backlog", "bot-proposals"] as const,
  bots: ["bots"] as const,
  backlogItem: (itemId: string) => ["backlog", itemId] as const,
} as const;
