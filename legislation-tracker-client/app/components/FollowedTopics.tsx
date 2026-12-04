"use client";

import { createContext, useContext, useMemo, type ReactNode } from "react";

const FollowedTopics = createContext<ReadonlySet<number>>(new Set());

export function FollowedTopicsProvider({ ids, children }: { ids: readonly number[]; children: ReactNode }) {
  const followed = useMemo(() => new Set(ids), [ids]);
  return <FollowedTopics.Provider value={followed}>{children}</FollowedTopics.Provider>;
}

export function useFollowedTopics() {
  return useContext(FollowedTopics);
}
