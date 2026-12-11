import type { DiscoveryStatus } from "@/api/types";
import type { SignalTone } from "@/domain/status";

export function discoveryTone(status: DiscoveryStatus | string): SignalTone {
  switch (status) {
    case "ACTIVE":
      return "running";
    case "CONFIRMED":
      return "pass";
    case "DISCARDED":
      return "idle";
    default:
      return "idle";
  }
}

export function discoveryLabel(status: DiscoveryStatus | string): string {
  switch (status) {
    case "ACTIVE":
      return "Activa";
    case "CONFIRMED":
      return "Confirmada";
    case "DISCARDED":
      return "Descartada";
    default:
      return status;
  }
}
