import type { ComponentPropsWithRef } from "react";
import styles from "./action-button.module.css";

// Keep each control's resting appearance; share feedback for enabled actions.
export default function ActionButton({ className = "", ...props }: ComponentPropsWithRef<"button">) {
  return <button type="button" className={`${styles.action} ${className}`} {...props} />;
}
