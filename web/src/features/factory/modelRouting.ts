import type { RoleRouting } from "@/api/types";

export const reasoningOptions = [
  { value: "", label: "Automático" },
  { value: "low", label: "Ligero" },
  { value: "medium", label: "Medio" },
  { value: "high", label: "Alto" },
  { value: "xhigh", label: "Muy alto" },
] as const;

export function splitModel({ runner, model }: RoleRouting) {
  const marker = model.lastIndexOf("@");
  const effort = model.slice(marker + 1);
  if (runner === "codex" && marker > 0 && effort && reasoningOptions.some(o => o.value === effort)) {
    return { base: model.slice(0, marker), effort };
  }
  return { base: model, effort: "" };
}

export function withEffort(base: string, effort: string) {
  return base && effort ? `${base}@${effort}` : base;
}
