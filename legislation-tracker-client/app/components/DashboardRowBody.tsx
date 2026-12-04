import type { ReactNode } from "react";
import LoadingSpinner from "./LoadingSpinner";
import styles from "./dashboard-row.module.css";

export default function DashboardRowBody({ kind, loading, label, children }: {
  kind: "bill" | "legislator" | "billDiscovery" | "legislatorDiscovery";
  loading: boolean;
  label: string;
  children?: ReactNode;
}) {
  return <div className={styles[kind]} aria-busy={loading}>
    {loading ? <div className={styles.loading}><LoadingSpinner label={label} /></div> : children}
  </div>;
}
