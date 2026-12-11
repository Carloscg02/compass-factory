import { useAttentionTasks } from "@/hooks/useTasks";

/** Live count of tasks awaiting approval or ADR human decision. */
export function useAttentionCount(): number {
  const { data } = useAttentionTasks();
  return data?.length ?? 0;
}
