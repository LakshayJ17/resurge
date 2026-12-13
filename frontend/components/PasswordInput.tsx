"use client";

import { useState, type ComponentPropsWithoutRef } from "react";
import { Icon } from "./Icon";

type Props = Omit<ComponentPropsWithoutRef<"input">, "type"> & {
  id: string;
  fieldName?: string;
};

export function PasswordInput({ fieldName = "password", ...props }: Props) {
  const [visible, setVisible] = useState(false);
  const action = `${visible ? "Hide" : "Show"} ${fieldName}`;

  return (
    <div className="password-input">
      <input {...props} type={visible ? "text" : "password"} spellCheck={false} autoCapitalize="none" autoCorrect="off" />
      <button type="button" aria-controls={props.id} aria-label={action} title={action}
        disabled={props.disabled} onMouseDown={e => e.preventDefault()} onClick={() => setVisible(v => !v)}>
        <Icon name={visible ? "eyeOff" : "eye"} size={20} />
      </button>
    </div>
  );
}
