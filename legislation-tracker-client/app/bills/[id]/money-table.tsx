import type { ReactNode } from "react";
import styles from "./money-table.module.css";

export function MoneyTable({ children }: { children: ReactNode }) {
  return <table className={styles.table} aria-label="Money provisions">
    <thead><tr>
      <th scope="col">Provision</th>
      <th scope="col">Description</th>
    </tr></thead>
    <tbody>{children}</tbody>
  </table>;
}
