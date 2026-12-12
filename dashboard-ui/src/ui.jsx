import { useEffect, useState } from "react";
import { Card, Checkbox, Chip, Input, Label, ListBox, Select } from "@heroui/react";

// Frosted panel used for every section and card.
export function Glass({ className = "", children, ...rest }) {
  return (
    <Card variant="transparent" className={`glass ${className}`} {...rest}>
      {children}
    </Card>
  );
}

export function Metric({ name, value }) {
  return (
    <Glass className="p-4">
      <small className="text-muted">{name}</small>
      <strong className="mt-2 block text-3xl tabular-nums">{String(value)}</strong>
    </Glass>
  );
}

export function Empty({ children }) {
  return <p className="rounded-xl border border-dashed border-border p-6 text-muted">{children}</p>;
}

export function Tone({ children, tone }) {
  const color = tone === "in_stock" ? "success" : tone === "out_of_stock" ? "danger" : "warning";
  return (
    <Chip color={color} variant="soft" size="sm">
      {children}
    </Chip>
  );
}

export function DataTable({ head, rows }) {
  return (
    <Glass className="my-4 overflow-auto">
      <table className="w-full whitespace-nowrap text-sm">
        <thead>
          <tr>
            {head.map((h) => (
              <th key={h} className="border-b border-border px-3 py-3 text-left text-xs font-semibold uppercase tracking-wide text-muted">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>
              {row.map((cell, j) => (
                <td key={j} className="border-b border-border px-3 py-3">
                  {String(cell ?? "—")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </Glass>
  );
}

// Option values are strings; "" needs a non-empty react-aria key.
const keyOf = (v) => (v === "" || v == null ? "__empty__" : String(v));
const valueOf = (k) => (k === "__empty__" ? "" : k);

export function Pick({ label, options, value, onChange }) {
  const items = options.map((o) => (typeof o === "string" ? { value: o, label: o } : o));
  return (
    <Select
      aria-label={label}
      className="grid gap-1 min-w-0"
      selectedKey={keyOf(value)}
      onSelectionChange={(k) => onChange(valueOf(String(k)))}
    >
      <Label>{label}</Label>
      <Select.Trigger>
        <Select.Value />
        <Select.Indicator />
      </Select.Trigger>
      <Select.Popover>
        <ListBox>
          {items.map((it) => (
            <ListBox.Item key={keyOf(it.value)} id={keyOf(it.value)} textValue={it.label}>
              {it.label}
              <ListBox.ItemIndicator />
            </ListBox.Item>
          ))}
        </ListBox>
      </Select.Popover>
    </Select>
  );
}

export function Field({ label, value, onChange, type = "text", placeholder, disabled, autoComplete }) {
  return (
    <div className="grid gap-1 min-w-0">
      <Label>{label}</Label>
      <Input
        type={type}
        value={value ?? ""}
        placeholder={placeholder}
        disabled={disabled}
        autoComplete={autoComplete}
        aria-label={label}
        onChange={(e) => onChange(type === "number" ? (e.target.value === "" ? null : Number(e.target.value)) : e.target.value)}
      />
    </div>
  );
}

// Comma-separated list field. Keeps typed text (a trailing comma survives a keystroke) and resyncs when the config changes underneath it.
const parseList = (v) => v.split(",").map((s) => s.trim()).filter(Boolean);
export function ListField({ label, items = [], onChange }) {
  const [text, setText] = useState(items.join(", "));
  useEffect(() => {
    if (JSON.stringify(parseList(text)) !== JSON.stringify(items)) setText(items.join(", "));
  }, [items]);
  return (
    <Field
      label={label}
      value={text}
      onChange={(v) => {
        setText(v);
        onChange(parseList(v));
      }}
    />
  );
}

export function Check({ label, checked, onChange, disabled }) {
  return (
    <Checkbox isSelected={!!checked} isDisabled={disabled} onChange={onChange} className="flex-row! cursor-pointer items-center justify-start gap-2">
      <Checkbox.Control className="grid size-5 shrink-0 place-items-center rounded-md border border-border bg-background data-[selected=true]:border-accent data-[selected=true]:bg-accent">
        <Checkbox.Indicator />
      </Checkbox.Control>
      <Checkbox.Content>
        <Label className="text-sm">{label}</Label>
      </Checkbox.Content>
    </Checkbox>
  );
}

