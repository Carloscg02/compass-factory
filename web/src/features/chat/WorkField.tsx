import { SelectField } from "@/ui/Field";

/** Whether the agent of a thread only reads, or also changes the code in a copy of its own. */
export function WorkField({
  works,
  onChange,
  disabled,
}: {
  works: boolean;
  onChange: (works: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <div className="flex flex-col gap-2">
      <SelectField
        label="Permiso"
        value={works ? "work" : "read"}
        onChange={(event) => onChange(event.target.value === "work")}
        options={[
          { value: "read", label: "Solo leer" },
          { value: "work", label: "Cambiar código en una copia" },
        ]}
        disabled={disabled}
      />
      {works && (
        <p className="text-dense text-text-secondary lg:text-meta">
          Edita y ejecuta órdenes en una copia aparte. Tú revisas los cambios y decides si van a un PR. Úsalo solo con
          repositorios de los que te fíes: el agente puede leer su propia cuenta.
        </p>
      )}
    </div>
  );
}
