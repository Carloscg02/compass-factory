import { Bell, BellRing } from "lucide-react";
import { useState } from "react";
import { Button, IconButton } from "@/ui/Button";
import { Sheet } from "@/ui/Sheet";
import { useNotices, type NoticesState } from "./useNotices";

const EXPLAINED: Record<Exclude<NoticesState, "hidden">, string> = {
  off: "Recibe un aviso en este dispositivo cuando termine una respuesta y no la estés mirando. Lleva el nombre del hilo, nunca la respuesta.",
  on: "Este dispositivo te avisa cuando termina una respuesta que no estás mirando.",
  blocked:
    "Los avisos de kband están bloqueados en este dispositivo. Actívalos en los ajustes del navegador o del teléfono y vuelve aquí.",
  install:
    "En el iPhone hace falta tener kband en la pantalla de inicio: abre esta página en Safari, toca Compartir y «Añadir a pantalla de inicio». Entra desde ese icono y vuelve aquí.",
  old: "Este dispositivo necesita iOS 16.4 o posterior para recibir avisos.",
  update: "Hay una versión nueva de kband. Recarga con el botón de arriba para poder activar los avisos.",
  unsupported: "Este navegador no puede recibir avisos de kband.",
};

/** The bell of the list of threads. Nothing where the server cannot send notices. */
export function Notices() {
  const { state, busy, error, enable, disable } = useNotices();
  const [open, setOpen] = useState(false);
  if (state === "hidden") return null;
  const Icon = state === "on" ? BellRing : Bell;

  return (
    <>
      <IconButton label={state === "on" ? "Avisos activados" : "Avisos"} onClick={() => setOpen(true)}>
        <Icon aria-hidden="true" className="size-5" strokeWidth={1.5} />
      </IconButton>
      <Sheet
        open={open}
        onClose={() => setOpen(false)}
        title="Avisos en este dispositivo"
        footer={
          state === "off" ? (
            <Button variant="primary" busy={busy} onClick={() => void enable()}>
              Activar
            </Button>
          ) : (
            state === "on" && (
              <Button busy={busy} onClick={() => void disable()}>
                Desactivar
              </Button>
            )
          )
        }
      >
        <div className="flex flex-col gap-3 px-4 py-4 text-body text-text-secondary lg:px-6 lg:text-dense">
          <p>{EXPLAINED[state]}</p>
          {error && (
            <p role="alert" className="text-signal-fail">
              {error}
            </p>
          )}
        </div>
      </Sheet>
    </>
  );
}
