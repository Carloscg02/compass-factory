import { useCallback, useState } from "react";
import { readLocal, writeLocal } from "./localText";

/** What was being written survives a reload. `initial` is proposed when nothing was. */
export function useDraft(id: string, initial = ""): [string, (text: string) => void] {
  const name = `draft.${id}`;
  const [state, setState] = useState({ name, text: readLocal(name) || initial });
  const text = state.name === name ? state.text : readLocal(name) || initial;
  const write = useCallback(
    (next: string) => {
      setState({ name, text: next });
      writeLocal(name, next);
    },
    [name],
  );
  return [text, write];
}
