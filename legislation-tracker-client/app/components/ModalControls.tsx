import ActionButton from "./ActionButton";
import type { ComponentPropsWithRef, ReactNode } from "react";
import styles from "./modal-frame.module.css";

export function ModalHeader({ children, leading, actions }: { children: ReactNode; leading?: ReactNode; actions?: ReactNode }) {
  return <header className={styles.header}>{leading}<div className={styles.identity}>{children}</div>{actions && <ModalActions>{actions}</ModalActions>}</header>;
}

export function ModalTitle({ id, children }: { id: string; children: ReactNode }) {
  return <h2 id={id} className={styles.title}>{children}</h2>;
}

export function ModalActions({ children }: { children: ReactNode }) {
  return <div className={styles.actions}>{children}</div>;
}

export function ModalButton({ variant = "secondary", className = "", ...props }: ComponentPropsWithRef<"button"> & { variant?: "primary" | "secondary" }) {
  return <ActionButton data-modal-action={variant} className={`${styles.action} ${className}`} {...props} />;
}

export function ModalCloseButton({ label, onClose }: { label: string; onClose: () => void }) {
  return <ModalButton aria-label={label} ref={button => { if (button) button.autofocus = true; }} onClick={onClose}>Close <span aria-hidden="true">✕</span></ModalButton>;
}
