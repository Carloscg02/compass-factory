import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "@/ui/Button";
import { chatApi, chatErrorMessage } from "./api";

/** Does what a thread repeats without waiting for its time. */
export function DoNow({ id, disabled, onDone }: { id: string; disabled: boolean; onDone?: () => void }) {
  // The same one if it has to be tapped again: it may have arrived.
  const [clientId] = useState(() => crypto.randomUUID());
  const ask = useMutation({ mutationFn: () => chatApi.doNow(id, clientId), onSuccess: onDone });
  return (
    <div className="flex flex-col items-start gap-2">
      {/* Once accepted it goes away by itself, when the thread says that it is working. */}
      <Button size="sm" disabled={disabled || ask.isPending || ask.isSuccess} onClick={() => ask.mutate()}>
        Hacerla ahora
      </Button>
      {ask.error && (
        <p role="alert" className="text-dense text-signal-fail lg:text-meta">
          {chatErrorMessage(ask.error)}
        </p>
      )}
    </div>
  );
}
