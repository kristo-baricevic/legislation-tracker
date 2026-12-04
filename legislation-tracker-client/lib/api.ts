/**
 * Backend API base URL and auth helpers.
 * Set NEXT_PUBLIC_API_URL in .env.local (e.g. http://localhost:8000).
 */

import {
  isBillContractSummariesPage,
  isBillContractSummary,
  isLegalNlpDefinitionItemsPage,
  isLegalNlpEvidencePage,
  isLegalNlpFinancialItemsPage,
  isLegalNlpReaderItemsPage,
  isLegalNlpTimelineItemsPage,
  isOfficialSummaryResponse,
  type BillContractSummary,
  type ContractJson,
  type EvidenceSpanItem,
  type FinancialAction,
  type LegalNlpDefinitionItemsPage,
  type LegalNlpEvidencePage,
  type LegalNlpFinancialItemsPage,
  type LegalNlpReaderItemsPage,
  type LegalNlpTimelineItemsPage,
  type OfficialSummaryResponse,
  type PageResponse,
} from "./contracts.ts";

export type { EvidenceSpanItem } from "./contracts.ts";
import {
  announceTrackingChange, assertPersonalizedScope, assertSessionTransitionScope,
  beginSessionTransition, capturePersonalizedScope, endSessionTransition,
  isPersonalizedScopeCurrent, markSessionLost, noteAuthenticatedResponse,
  observeSession, sessionTransitionInProgress, subscribePersonalizedChanges,
  type PersonalizedRequestOptions, type PersonalizedScope,
} from "./personalized-scope.ts";
export { capturePersonalizedScope, isPersonalizedScopeCurrent, subscribePersonalizedChanges };
export type { PersonalizedRequestOptions, PersonalizedScope };

const getApiUrl = () =>
  typeof window !== "undefined"
    ? (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000")
    : process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export function getApiBase(): string {
  return getApiUrl().replace(/\/$/, "");
}

let bootstrappedCsrfToken: string | null = null;
let refreshInFlight: { scope: PersonalizedScope; promise: Promise<boolean>; controller: AbortController } | null = null;
const AUTH_REFRESH_LOCK = "legislation-tracker-auth-refresh";
subscribePersonalizedChanges(change => {
  if (change.kind !== "session") return;
  refreshInFlight?.controller.abort();
  refreshInFlight = null;
  bootstrappedCsrfToken = null;
});

function getCsrfToken(): string | null {
  if (typeof document === "undefined") return null;
  const cookie = document.cookie
    .split(";")
    .map((part) => part.trim())
    .find((part) => part.startsWith("csrftoken="));
  return cookie
    ? decodeURIComponent(cookie.slice("csrftoken=".length))
    : bootstrappedCsrfToken;
}

function csrfHeaders(headers?: HeadersInit): Headers {
  const result = new Headers(headers);
  const csrfToken = getCsrfToken();
  if (csrfToken) result.set("X-CSRFToken", csrfToken);
  return result;
}

async function bootstrapCsrf(options?: PersonalizedRequestOptions): Promise<void> {
  const base = getApiBase();
  const res = await fetch(`${base}/api/auth/csrf/`, { credentials: "include", ...(options?.signal ? { signal: options.signal } : {}) });
  if (options?.scope) assertPersonalizedScope(options.scope, options.signal);
  if (!res.ok) throw await responseError(res, "Failed to initialize sign-in security");
  const data = (await res.json()) as { csrf_token?: string };
  if (options?.scope) assertPersonalizedScope(options.scope, options.signal);
  bootstrappedCsrfToken = data.csrf_token ?? getCsrfToken();
  if (!bootstrappedCsrfToken) {
    throw new ApiError("Failed to initialize sign-in security", res.status);
  }
}

async function ensureCsrf(options?: PersonalizedRequestOptions): Promise<void> {
  if (!getCsrfToken()) await bootstrapCsrf(options);
}

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function responseError(res: Response, fallback: string): Promise<ApiError> {
  const data = await res.json().catch(() => ({}));
  return new ApiError(data.detail ?? data.error ?? fallback, res.status);
}

export interface AuthSession {
  dashboard_revision?: string;
  tracking_revision?: string;
  research_revision?: string;
  current_congress?: number;
  authenticated: true;
  user: {
    email: string;
    is_superuser?: boolean;
  };
}

export interface RegisterResponse {
  detail: string;
}

export async function login(email: string, password: string): Promise<AuthSession> {
  const scope = beginSessionTransition();
  const signal = AbortSignal.timeout(20_000);
  try {
  const base = getApiBase();
  await bootstrapCsrf({ signal });
  assertSessionTransitionScope(scope);
  const res = await fetch(`${base}/api/auth/session/`, {
    method: "POST",
    headers: csrfHeaders({ "Content-Type": "application/json" }),
    credentials: "include",
    signal,
    body: JSON.stringify({ email: email.trim().toLowerCase(), password }),
  });
  assertSessionTransitionScope(scope);
  if (!res.ok) {
    throw await responseError(res, "Login failed");
  }
  const session = await res.json() as AuthSession;
  assertSessionTransitionScope(scope);
  endSessionTransition(session.user.email, scope);
  return session;
  } catch (error) { endSessionTransition(undefined, scope); throw error; }
}

export async function register(email: string, password: string): Promise<RegisterResponse> {
  const base = getApiBase();
  await bootstrapCsrf();
  const res = await fetch(`${base}/api/auth/register/`, {
    method: "POST",
    headers: csrfHeaders({ "Content-Type": "application/json" }),
    credentials: "include",
    body: JSON.stringify({ email: email.trim().toLowerCase(), password }),
  });
  if (!res.ok) {
    throw await responseError(res, "Registration failed");
  }
  return res.json();
}

async function refreshSession(options: PersonalizedRequestOptions & { scope: PersonalizedScope }): Promise<boolean> {
  assertPersonalizedScope(options.scope, options.signal);
  await ensureCsrf(options);
  assertPersonalizedScope(options.scope, options.signal);
  const base = getApiBase();
  const res = await fetch(`${base}/api/auth/session/refresh/`, {
    method: "POST",
    headers: csrfHeaders({ "Content-Type": "application/json" }),
    credentials: "include",
    ...(options.signal ? { signal: options.signal } : {}),
  });
  assertPersonalizedScope(options.scope, options.signal);
  return res.ok;
}

async function tryRefreshSession(options: PersonalizedRequestOptions & { scope: PersonalizedScope }): Promise<boolean> {
  assertPersonalizedScope(options.scope, options.signal);
  if (refreshInFlight && refreshInFlight.scope.sessionGeneration === options.scope.sessionGeneration) {
    const value = await refreshInFlight.promise;
    assertPersonalizedScope(options.scope, options.signal);
    return value;
  }
  const controller = new AbortController();
  // Refresh belongs to the account. Each caller rechecks its own scope afterward.
  const sharedOptions = { scope: { ...options.scope, sessionOnly: true as const }, signal: controller.signal };
  const refresh: Promise<boolean> =
    typeof navigator !== "undefined" && navigator.locks
      ? navigator.locks
          .request<Promise<boolean>>(AUTH_REFRESH_LOCK, () => refreshSession(sharedOptions))
          .then((result) => result)
      : refreshSession(sharedOptions);
  const record = { scope: options.scope, promise: refresh, controller };
  const trackedRefresh = refresh.finally(() => {
    if (refreshInFlight === record) refreshInFlight = null;
  });
  record.promise = trackedRefresh;
  refreshInFlight = record;
  const result = await trackedRefresh;
  assertPersonalizedScope(options.scope, options.signal);
  return result;
}

export async function getSession(retriedOrOptions: boolean | PersonalizedRequestOptions = false, dashboard = false): Promise<AuthSession | null> {
  if (sessionTransitionInProgress()) return null;
  const options = typeof retriedOrOptions === "boolean" ? {} : retriedOrOptions;
  const scope = options.scope ?? capturePersonalizedScope();
  const retried = typeof retriedOrOptions === "boolean" && retriedOrOptions;
  assertPersonalizedScope(scope, options.signal);
  const base = getApiBase();
  const res = await fetch(`${base}/api/auth/session/current/${dashboard ? "?dashboard=1" : ""}`, {
    credentials: "include",
    ...(options.signal ? { signal: options.signal } : {}),
  });
  assertPersonalizedScope(scope, options.signal);
  if (res.status === 401 && !retried && (await tryRefreshSession({ ...options, scope }))) {
    return getSessionResponse({ ...options, scope }, dashboard);
  }
  if (res.status === 401 || res.status === 403) { markSessionLost(); return null; }
  if (!res.ok) throw await responseError(res, "Failed to load session");
  const result = await res.json() as AuthSession;
  assertPersonalizedScope(scope, options.signal);
  observeSession(result.user.email);
  return result;
}

async function getSessionResponse(options: PersonalizedRequestOptions & { scope: PersonalizedScope }, dashboard: boolean): Promise<AuthSession | null> {
  assertPersonalizedScope(options.scope, options.signal);
  const response = await fetch(`${getApiBase()}/api/auth/session/current/${dashboard ? "?dashboard=1" : ""}`, { credentials: "include", ...(options.signal ? { signal: options.signal } : {}) });
  assertPersonalizedScope(options.scope, options.signal);
  if (response.status === 401 || response.status === 403) { markSessionLost(); return null; }
  if (!response.ok) throw await responseError(response, "Failed to load session");
  const result = await response.json() as AuthSession;
  assertPersonalizedScope(options.scope, options.signal);
  observeSession(result.user.email);
  return result;
}

export async function logout(): Promise<void> {
  const scope = beginSessionTransition();
  const signal = AbortSignal.timeout(20_000);
  try {
  const base = getApiBase();
  await ensureCsrf({ signal });
  assertSessionTransitionScope(scope);
  const res = await fetch(`${base}/api/auth/session/logout/`, {
    method: "POST",
    headers: csrfHeaders({ "Content-Type": "application/json" }),
    credentials: "include",
    signal,
  });
  assertSessionTransitionScope(scope);
  if (!res.ok) throw await responseError(res, "Logout failed");
  endSessionTransition(null, scope);
  } catch (error) { endSessionTransition(undefined, scope); throw error; }
}

export async function publicGet<T = unknown>(
  path: string,
  options?: { signal?: AbortSignal; credentials?: "omit" },
): Promise<T> {
  const base = getApiBase();
  const res = await fetch(
    `${base}${path}`,
    options,
  );
  if (!res.ok) {
    throw await responseError(res, `Request failed: ${res.status}`);
  }
  return res.json();
}

export function authGet<T = unknown>(path: string, options: boolean | PersonalizedRequestOptions = false): Promise<T> {
  return authRequest<T>("GET", path, undefined, options);
}

export function authPost<T = unknown>(
  path: string,
  body?: object,
  options: boolean | PersonalizedRequestOptions = false,
): Promise<T> {
  return authRequest<T>("POST", path, body, options);
}

export function authPut<T = unknown>(
  path: string,
  body: object,
  options: boolean | PersonalizedRequestOptions = false,
): Promise<T> {
  return authRequest<T>("PUT", path, body, options);
}

export function authDelete(path: string, options: boolean | PersonalizedRequestOptions = false): Promise<void> {
  return authRequest<void>("DELETE", path, undefined, options);
}

async function authRequest<T>(method: string, path: string, body: object | undefined, options: boolean | PersonalizedRequestOptions, retry = false): Promise<T> {
  const request = typeof options === "boolean" ? {} : options;
  const scope = request.scope ?? capturePersonalizedScope();
  assertPersonalizedScope(scope, request.signal);
  if (method !== "GET") await ensureCsrf({ ...request, scope });
  assertPersonalizedScope(scope, request.signal);
  const response = await fetch(`${getApiBase()}${path}`, {
    credentials: "include", ...(request.signal ? { signal: request.signal } : {}),
    ...(method !== "GET" ? { method, headers: csrfHeaders(method === "DELETE" ? undefined : { "Content-Type": "application/json" }), ...(body === undefined ? {} : { body: JSON.stringify(body) }) } : {}),
  });
  assertPersonalizedScope(scope, request.signal);
  if (response.status === 401 && !retry && options !== true) {
    if (await tryRefreshSession({ ...request, scope })) {
      assertPersonalizedScope(scope, request.signal);
      return authRequest<T>(method, path, body, { ...request, scope }, true);
    }
  }
  if (!response.ok) {
    const error = await responseError(response, `Request failed: ${response.status}`);
    assertPersonalizedScope(scope, request.signal);
    if (response.status === 401 || response.status === 403) markSessionLost();
    throw error;
  }
  const value = method === "DELETE" || response.status === 204 ? undefined : await response.json();
  assertPersonalizedScope(scope, request.signal);
  noteAuthenticatedResponse();
  return value as T;
}

export interface BillTopicItem {
  topic_id: number;
  name: string;
  slug: string;
  confidence_score: number | null;
}

export interface BillListItem {
  sponsor_party?: string | null;
  card_summary?: string;
  enhancement_status?: "pending" | "running" | "succeeded" | null;
  enhancement_id?: number | null;
  id: number;
  jurisdiction: string;
  session: number;
  bill_number: string;
  title: string;
  status: string;
  sponsor_name: string | null;
  sponsor_id?: number | null;
  sponsor_state?: string | null;
  sponsor_bioguide_id?: string | null;
  congress_gov_url?: string | null;
  introduced_at: string | null;
  last_action_at: string | null;
  topics: BillTopicItem[];
  search_rank?: number | null;
  highlights?: SearchHighlight[];
}

export interface SearchHighlightSegment {
  text: string;
  matched: boolean;
}

export interface SearchHighlight {
  kind: "metadata" | "contract" | "document";
  segments: SearchHighlightSegment[];
}

export interface BillDocumentItem {
  id: number;
  reader_summary?: string | null;
  source_purpose?: string;
  version_label: string;
  source_order: number | null;
  is_active_version: boolean;
  content_type: string | null;
  file_size_bytes: number | null;
  source_url: string | null;
  downloaded_at: string | null;
  download_url: string | null;
  text_url: string | null;
}

export interface BillContractItem {
  id: number;
  schema_version: string;
  contract_json: ContractJson;
  contract_hash: string;
  computed_at: string;
  document: number | null;
  document_version_label: string | null;
  evidence_spans: EvidenceSpanItem[];
}

export interface BillContractsPage {
  count: number;
  next: string | null;
  previous: string | null;
  results: BillContractItem[];
}

export interface PassageAction {
  chamber: string;
  date: string;
  method: "unanimous_consent" | "voice_vote" | "without_objection";
  source_text: string;
  source_url: string;
}

export interface BillDetail extends BillListItem {
  passage_actions?: PassageAction[];
  summary: string | null;
  summary_source?: string | null;
  summary_action_date?: string | null;
  summary_version_code?: string | null;
  summary_last_updated_at?: string | null;
  processing_status: string;
  sponsor: number | null;
  source_api_id: string | null;
  documents: BillDocumentItem[];
  congress_gov_url: string | null;
  latest_contract: BillContractItem | null;
  created_at: string;
  updated_at: string;
}

export interface BillDetailSummary
  extends Omit<BillDetail, "summary" | "latest_contract"> {
  summary_preview: string | null;
  summary_has_more: boolean;
  summary_source: string | null;
  summary_action_date: string | null;
  summary_version_code: string | null;
  summary_last_updated_at: string | null;
  latest_contract: BillContractSummary | null;
}

export interface BillsPage {
  count: number;
  next: string | null;
  previous: string | null;
  results: BillListItem[];
}

export interface TopicItem {
  id: number;
  name: string;
  slug: string;
}

export interface BillFilterOptions {
  jurisdictions: string[];
  current_congress: number;
}

export interface GetBillsParams {
  signal?: AbortSignal;
  tracking?: "tracked" | "untracked";
  page?: number;
  session?: number;
  id?: number;
  bill_number?: string;
  status?: string;
  sponsor?: string;
  jurisdiction?: string;
  topic?: string;
  topic_id?: number;
  q?: string;
  sort?: "recent_activity" | "oldest_activity" | "relevance" | "unsorted";
}

export function parseTopicIdFromSearchParam(
  value: string | null | undefined,
): number | undefined {
  if (!value || !/^\d+$/.test(value)) return undefined;
  const topicId = Number(value);
  return Number.isSafeInteger(topicId) && topicId > 0 ? topicId : undefined;
}

export async function getBills(params?: GetBillsParams): Promise<BillsPage> {
  const sp = new URLSearchParams();
  if (params?.tracking) sp.set("tracking", params.tracking);
  if (params?.page != null) sp.set("page", String(params.page));
  if (params?.session != null) sp.set("session", String(params.session));
  if (params?.id != null) sp.set("id", String(params.id));
  if (params?.bill_number?.trim()) sp.set("bill_number", params.bill_number.trim());
  if (params?.status?.trim()) sp.set("status", params.status.trim());
  if (params?.sponsor?.trim()) sp.set("sponsor", params.sponsor.trim());
  if (params?.jurisdiction?.trim()) sp.set("jurisdiction", params.jurisdiction.trim());
  if (params?.topic?.trim()) sp.set("topic", params.topic.trim());
  if (params?.topic_id != null) sp.set("topic_id", String(params.topic_id));
  if (params?.q?.trim()) sp.set("q", params.q.trim());
  if (params?.sort) sp.set("sort", params.sort);
  const q = sp.toString();
  const path = `/api/bills/${q ? `?${q}` : ""}`;
  const options = params?.signal ? { signal: params.signal } : undefined;
  return params?.tracking ? authGet<BillsPage>(path, options) : publicGet<BillsPage>(path, options);
}

export async function getTopics(): Promise<TopicItem[]> {
  return publicGet<TopicItem[]>("/api/topics/");
}

export async function getBillFilterOptions(): Promise<BillFilterOptions> {
  return publicGet<BillFilterOptions>("/api/bills/filter-options/");
}

export function getBill(
  id: number,
  params: { contractView: "summary"; signal?: AbortSignal },
): Promise<BillDetailSummary>;
export function getBill(
  id: number,
  params?: { contractView?: undefined; signal?: AbortSignal },
): Promise<BillDetail>;
export async function getBill(
  id: number,
  params?: { contractView?: "summary"; signal?: AbortSignal },
): Promise<BillDetail | BillDetailSummary> {
  const search = new URLSearchParams();
  if (params?.contractView) search.set("contract_view", params.contractView);
  const query = search.toString();
  const path = `/api/bills/${id}/${query ? `?${query}` : ""}`;
  if (params?.contractView === "summary") {
    return guardedPublicGet(
      path,
      isBillDetailSummary,
      "Invalid compact bill response",
      params.signal,
    );
  }
  return publicGet<BillDetail>(path, { signal: params?.signal });
}

export type BillContractSummariesPage = PageResponse<BillContractSummary>;

export function getContract(contractId: number): Promise<BillContractItem> {
  return publicGet<BillContractItem>(`/api/contracts/${contractId}/`);
}

export function getContracts(
  billId: number,
  params: { view: "summary"; page?: number; signal?: AbortSignal },
): Promise<BillContractSummariesPage>;
export function getContracts(
  billId: number,
  params?: { view?: "full"; page?: number; signal?: AbortSignal },
): Promise<BillContractsPage>;
export async function getContracts(
  billId: number,
  params?: { view?: "summary" | "full"; page?: number; signal?: AbortSignal },
): Promise<BillContractsPage | BillContractSummariesPage> {
  const search = new URLSearchParams({ bill: String(billId) });
  if (params?.view) search.set("view", params.view);
  if (params?.page != null) search.set("page", String(params.page));
  const path = `/api/contracts/?${search}`;
  if (params?.view === "summary") {
    return guardedPublicGet(
      path,
      isBillContractSummariesPage,
      "Invalid contract summary response",
      params.signal,
    );
  }
  return publicGet<BillContractsPage>(path, { signal: params?.signal });
}

interface ReaderRequestOptions {
  grouped?: boolean;
  page?: number;
  pageSize?: number;
  signal?: AbortSignal;
}

function setReaderPagination(search: URLSearchParams, params?: ReaderRequestOptions): void {
  if (params?.page != null) search.set("page", String(params.page));
  if (params?.pageSize != null) search.set("page_size", String(params.pageSize));
}

function readerPath(contractId: number, action: string, search: URLSearchParams): string {
  const query = search.toString();
  return `/api/contracts/${contractId}/${action}/${query ? `?${query}` : ""}`;
}

async function guardedPublicGet<T>(
  path: string,
  guard: (value: unknown) => value is T,
  invalidMessage: string,
  signal?: AbortSignal,
): Promise<T> {
  const value: unknown = await publicGet(path, { signal });
  if (!guard(value)) throw new ApiError(invalidMessage, 502);
  return value;
}

export function getReaderItems(
  contractId: number,
  params?: ReaderRequestOptions,
): Promise<LegalNlpReaderItemsPage> {
  const search = new URLSearchParams();
  setReaderPagination(search, params);
  if (params?.grouped) search.set("grouped", "true");
  return guardedPublicGet(
    readerPath(contractId, "reader-items", search),
    isLegalNlpReaderItemsPage,
    "Invalid reader items response",
    params?.signal,
  );
}

export interface FinancialItemsParams extends ReaderRequestOptions {
  financialAction?: FinancialAction;
  fiscalYear?: number;
  lineItemId?: string;
  sectionId?: string;
}

export function getFinancialItems(
  contractId: number,
  params?: FinancialItemsParams,
): Promise<LegalNlpFinancialItemsPage> {
  const search = new URLSearchParams();
  setReaderPagination(search, params);
  if (params?.financialAction) search.set("financial_action", params.financialAction);
  if (params?.fiscalYear != null) search.set("fiscal_year", String(params.fiscalYear));
  if (params?.lineItemId) search.set("line_item_id", params.lineItemId);
  if (params?.sectionId) search.set("section_id", params.sectionId);
  return guardedPublicGet(
    readerPath(contractId, "financial-items", search),
    isLegalNlpFinancialItemsPage,
    "Invalid financial items response",
    params?.signal,
  );
}

export interface TimelineItemsParams extends ReaderRequestOptions {
  lineItemId?: string;
  sectionId?: string;
}

export function getTimelineItems(
  contractId: number,
  params?: TimelineItemsParams,
): Promise<LegalNlpTimelineItemsPage> {
  const search = new URLSearchParams();
  setReaderPagination(search, params);
  if (params?.lineItemId) search.set("line_item_id", params.lineItemId);
  if (params?.sectionId) search.set("section_id", params.sectionId);
  return guardedPublicGet(
    readerPath(contractId, "timeline-items", search),
    isLegalNlpTimelineItemsPage,
    "Invalid timeline items response",
    params?.signal,
  );
}

export interface DefinitionItemsParams extends ReaderRequestOptions {
  lineItemId?: string;
  unlinked?: boolean;
}

export function getDefinitionItems(
  contractId: number,
  params?: DefinitionItemsParams,
): Promise<LegalNlpDefinitionItemsPage> {
  const search = new URLSearchParams();
  setReaderPagination(search, params);
  if (params?.lineItemId) search.set("line_item_id", params.lineItemId);
  if (params?.unlinked != null) search.set("unlinked", String(params.unlinked));
  return guardedPublicGet(
    readerPath(contractId, "definition-items", search),
    isLegalNlpDefinitionItemsPage,
    "Invalid definition items response",
    params?.signal,
  );
}

export interface ContractEvidenceParams extends ReaderRequestOptions {
  lineItemId?: string;
  financialItemId?: string;
  definitionItemId?: string;
}

export function getContractEvidence(
  contractId: number,
  params: ContractEvidenceParams,
): Promise<LegalNlpEvidencePage> {
  const search = new URLSearchParams();
  setReaderPagination(search, params);
  if (params.lineItemId) search.set("line_item_id", params.lineItemId);
  if (params.financialItemId) search.set("financial_item_id", params.financialItemId);
  if (params.definitionItemId) search.set("definition_item_id", params.definitionItemId);
  return guardedPublicGet(
    readerPath(contractId, "evidence", search),
    isLegalNlpEvidencePage,
    "Invalid contract evidence response",
    params.signal,
  );
}

export function getOfficialSummary(
  billId: number,
  options?: { signal?: AbortSignal },
): Promise<OfficialSummaryResponse> {
  return guardedPublicGet(
    `/api/bills/${billId}/official-summary/`,
    isOfficialSummaryResponse,
    "Invalid official summary response",
    options?.signal,
  );
}

function isRecordValue(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isNullableStringValue(value: unknown): value is string | null {
  return typeof value === "string" || value === null;
}

function isBillDetailSummary(value: unknown): value is BillDetailSummary {
  if (!isRecordValue(value)) return false;
  return (
    Number.isInteger(value.id) &&
    typeof value.jurisdiction === "string" &&
    Number.isInteger(value.session) &&
    typeof value.bill_number === "string" &&
    typeof value.title === "string" &&
    typeof value.status === "string" &&
    isNullableStringValue(value.sponsor_name) &&
    isNullableStringValue(value.introduced_at) &&
    isNullableStringValue(value.last_action_at) &&
    Array.isArray(value.topics) &&
    isNullableStringValue(value.summary_preview) &&
    typeof value.summary_has_more === "boolean" &&
    isNullableStringValue(value.summary_source) &&
    isNullableStringValue(value.summary_action_date) &&
    isNullableStringValue(value.summary_version_code) &&
    isNullableStringValue(value.summary_last_updated_at) &&
    typeof value.processing_status === "string" &&
    (value.sponsor === null || Number.isInteger(value.sponsor)) &&
    isNullableStringValue(value.source_api_id) &&
    Array.isArray(value.documents) &&
    isNullableStringValue(value.congress_gov_url) &&
    (value.latest_contract === null || isBillContractSummary(value.latest_contract)) &&
    typeof value.created_at === "string" &&
    typeof value.updated_at === "string" &&
    !("summary" in value)
  );
}

export interface VoteListItem {
  id: number;
  bill: number | null;
  congress?: number;
  chamber: string;
  session_number: number | null;
  roll_number: number;
  vote_date: string;
  result: string;
  yeas: number;
  nays: number;
  question?: string;
  source_url?: string;
}

export interface VoteRecordItem {
  representative: RepresentativeItem;
  position: string;
  raw_position?: string;
}

export interface VoteDetailItem extends VoteListItem {
  records: VoteRecordItem[];
}

export interface VotesPage {
  count: number;
  next: string | null;
  previous: string | null;
  results: VoteListItem[];
}

export async function getVotes(
  billId: number,
  params?: { page?: number },
): Promise<VotesPage> {
  const search = new URLSearchParams({ bill: String(billId) });
  if (params?.page != null) search.set("page", String(params.page));
  return publicGet<VotesPage>(`/api/votes/?${search}`);
}

export async function getVote(voteId: number): Promise<VoteDetailItem> {
  return publicGet<VoteDetailItem>(`/api/votes/${voteId}/`);
}

export interface BillChangeEvent {
  id: number;
  type: string;
  occurred_at: string;
  summary: string;
  before: Record<string, unknown> | null;
  after: Record<string, unknown> | null;
  document_id: number | null;
  contract_id: number | null;
}

export interface BillChangesPage {
  results: BillChangeEvent[];
  page_end_cursor: string | null;
  stream_head_cursor: string | null;
  older_cursor: string | null;
  has_more_newer: boolean;
  has_more_older: boolean;
  unread_count: number | null;
  personalized: boolean;
  initial_window_truncated: boolean;
}

export function getBillChanges(
  billId: number,
  params?: { afterCursor?: string; beforeCursor?: string },
): Promise<BillChangesPage> {
  const search = new URLSearchParams();
  if (params?.afterCursor) search.set("after_cursor", params.afterCursor);
  if (params?.beforeCursor) search.set("before_cursor", params.beforeCursor);
  const query = search.toString();
  // Signed-in requests default to unread changes. History uses the public stream.
  return publicGet<BillChangesPage>(`/api/bills/${billId}/changes/${query ? `?${query}` : ""}`, { credentials: "omit" });
}

export function acknowledgeBillChanges(
  billId: number,
  cursor: string,
): Promise<{ unread_count: number | null }> {
  return authPost(`/api/bills/${billId}/changes/acknowledge/`, { cursor });
}

export interface ContractComparison {
  before: number;
  after: number;
  changes: Array<{
    path: string;
    operation: "added" | "removed" | "changed";
    before: unknown;
    after: unknown;
  }>;
  total_change_count: number;
  returned_change_count: number;
  truncated: boolean;
}

export function compareBillContracts(
  billId: number,
  before: number,
  after: number,
): Promise<ContractComparison> {
  return publicGet<ContractComparison>(
    `/api/bills/${billId}/comparisons/contracts/?before=${before}&after=${after}`,
  );
}

export interface DocumentComparison {
  before: number;
  after: number;
  sections: Array<{
    section_key: string;
    operation: "added" | "removed" | "modified";
    before_hash: string | null;
    after_hash: string | null;
  }>;
  total_change_count: number;
  returned_change_count: number;
  truncated: boolean;
  fallback: boolean;
  truncation_reasons: string[];
}

export interface DocumentSectionComparison {
  section_key: string;
  operations: Array<{
    operation: "replace" | "delete" | "insert";
    before: string[];
    after: string[];
  }>;
  truncated: boolean;
  truncation_reasons: string[];
}

export function compareBillDocumentSection(
  billId: number,
  before: number,
  after: number,
  sectionKey: string,
): Promise<DocumentSectionComparison> {
  const search = new URLSearchParams({
    before: String(before),
    after: String(after),
    section_key: sectionKey,
  });
  return publicGet<DocumentSectionComparison>(
    `/api/bills/${billId}/comparisons/documents/section/?${search}`,
  );
}

export function compareBillDocuments(
  billId: number,
  before: number,
  after: number,
): Promise<DocumentComparison> {
  return publicGet<DocumentComparison>(
    `/api/bills/${billId}/comparisons/documents/?before=${before}&after=${after}`,
  );
}

export async function compareBillDocumentPassages(billId: number, before: number, after: number, sectionKeys: string[]): Promise<DocumentSectionComparison[]> {
  if (!sectionKeys.length) return [];
  const search = new URLSearchParams({ before: String(before), after: String(after) });
  sectionKeys.forEach(key => search.append("section_keys", key));
  const data = await publicGet<{ results: DocumentSectionComparison[] }>(`/api/bills/${billId}/comparisons/documents/section/?${search}`);
  return data.results;
}

export interface RelatedBillItem {
  bill: BillListItem;
  similarity_score: number;
  method: string;
}

export interface RelatedBillsResponse {
  results: RelatedBillItem[];
}

export async function getRelatedBills(
  id: number,
  params?: { limit?: number },
): Promise<RelatedBillsResponse> {
  const sp = new URLSearchParams();
  if (params?.limit != null) sp.set("limit", String(params.limit));
  const q = sp.toString();
  return publicGet<RelatedBillsResponse>(`/api/bills/${id}/related/${q ? `?${q}` : ""}`);
}

export interface RepresentativeItem {
  id: number;
  bioguide_id: string;
  name: string;
  chamber: string;
  party: string;
  state: string;
  district: string | null;
  first_name: string;
  last_name: string;
  official_website_url: string | null;
  image_url: string | null;
  is_current: boolean;
}

export interface RepresentativesPage {
  count: number;
  next: string | null;
  previous: string | null;
  results: RepresentativeItem[];
}

export async function getRepresentatives(params?: {
  tracking?: "tracked" | "untracked";
  party?: string;
  search?: string;
  state?: string;
  chamber?: string;
  is_current?: boolean;
  page?: number;
  page_size?: number;
}): Promise<RepresentativesPage> {
  const sp = new URLSearchParams();
  if (params?.state) sp.set("state", params.state);
  if (params?.party) sp.set("party", params.party);
  if (params?.search?.trim()) sp.set("search", params.search.trim());
  if (params?.chamber) sp.set("chamber", params.chamber);
  if (params?.is_current != null) sp.set("is_current", String(params.is_current));
  if (params?.page != null) sp.set("page", String(params.page));
  if (params?.page_size != null) sp.set("page_size", String(params.page_size));
  if (params?.tracking) sp.set("tracking", params.tracking);
  const q = sp.toString();
  const path = `/api/representatives/${q ? `?${q}` : ""}`;
  return params?.tracking ? authGet<RepresentativesPage>(path) : publicGet<RepresentativesPage>(path);
}

export async function getAllCurrentRepresentatives(): Promise<RepresentativeItem[]> {
  const results: RepresentativeItem[] = [];
  let pageNumber = 1;
  while (true) {
    const page = await getRepresentatives({
      is_current: true,
      page: pageNumber,
      page_size: 100,
    });
    results.push(...page.results);
    if (!page.next || results.length >= page.count) return results;
    pageNumber += 1;
  }
}

export interface RepresentativeInsight {
  representative_id: number;
  congress: number;
  total_roll_calls: number;
  ingested_roll_calls: number;
  discovered_roll_calls: number;
  participation_numerator: number;
  participation_denominator: number;
  participation_rate: number | null;
  position_counts: Record<string, number>;
  first_vote_at: string | null;
  last_vote_at: string | null;
  coverage_complete: boolean;
  coverage_reason: string | null;
  sponsored_bill_count: number;
  active_cosponsored_bill_count: number;
  committee_count: number;
}

export interface RepresentativeComparison {
  left_representative_id: number;
  right_representative_id: number;
  congress: number;
  shared_vote_count: number;
  agree_count: number;
  disagreement_count: number;
  excluded_shared_vote_count: number;
  agreement_rate: number | null;
  coverage_complete: boolean;
  reason: string | null;
  shared_votes: Array<{
    vote_id: number;
    bill_id: number | null;
    vote_date: string;
    question: string;
    result: string;
    left_position: string;
    right_position: string;
  }>;
  returned_shared_vote_count: number;
  shared_votes_truncated: boolean;
}

export interface CommitteeMembershipItem {
  committee: {
    id: number;
    system_code: string;
    name: string;
    chamber: string;
  };
  congress: number;
  rank: number | null;
  role: string;
  is_current: boolean;
}

export interface BillCosponsorItem {
  bill: BillListItem;
  sponsorship_date: string | null;
  is_original_cosponsor: boolean;
  withdrawn_at: string | null;
}

export function getRepresentative(id: number, signal?: AbortSignal): Promise<RepresentativeItem> {
  return publicGet<RepresentativeItem>(`/api/representatives/${id}/`, { signal });
}

export function getRepresentativeInsights(
  id: number,
  congress: number,
): Promise<RepresentativeInsight> {
  return publicGet<RepresentativeInsight>(`/api/representatives/${id}/insights/?congress=${congress}`);
}

export function getRepresentativeSponsoredBills(
  id: number,
  congress: number,
  page = 1,
  topicId?: number,
): Promise<{ count: number; next: string | null; previous: string | null; results: BillListItem[] }> {
  return publicGet(`/api/representatives/${id}/sponsored-bills/?congress=${congress}&page=${page}${topicId ? `&topic_id=${topicId}` : ""}`);
}

export function getRepresentativeCosponsoredBills(
  id: number,
  congress: number,
  page = 1,
  topicId?: number,
): Promise<{ count: number; next: string | null; previous: string | null; results: BillCosponsorItem[] }> {
  return publicGet(`/api/representatives/${id}/cosponsored-bills/?congress=${congress}&page=${page}${topicId ? `&topic_id=${topicId}` : ""}`);
}

export function getRepresentativeCommittees(
  id: number,
  congress: number,
  page = 1,
): Promise<{ count: number; next: string | null; previous: string | null; results: CommitteeMembershipItem[] }> {
  return publicGet(`/api/representatives/${id}/committees/?congress=${congress}&page=${page}`);
}

export function compareRepresentatives(
  ids: [number, number],
  congress: number,
): Promise<RepresentativeComparison> {
  return publicGet<RepresentativeComparison>(
    `/api/representatives/compare/?ids=${ids.join(",")}&congress=${congress}`,
  );
}

export interface TrackedBillItem {
  id: number;
  bill: BillListItem;
  created_at: string;
}

export interface TrackedTopicItem {
  id: number;
  topic: TopicItem;
  created_at: string;
}

export function getTrackedTopics(): Promise<TrackedTopicItem[]> {
  return authGet<TrackedTopicItem[]>("/api/tracking/topics/");
}

export interface TrackedLegislatorItem {
  id: number;
  representative: RepresentativeItem;
  created_at: string;
  card?: {
    top_topics?: { id: number; name: string; count: number }[];
    topics_available?: boolean;
    research?: {status: string; period: number; overview_ready: boolean};
    biography: { text: string; source: { url: string; attribution: string; license: string } } | null;
    portrait: { url: string; source: { url: string; attribution: string; license: string } } | null;
    latest_bill: { id: number; title: string; bill_number: string; introduced_at: string; session: number } | null;
  };
}

export function getRepresentativeCard(id: number, signal?: AbortSignal) {
  return publicGet<NonNullable<TrackedLegislatorItem["card"]>>(`/api/representatives/${id}/card/`, { signal });
}

export interface TrackingSummary {
  bills: TrackedBillItem[];
  topics: TrackedTopicItem[];
  legislators: TrackedLegislatorItem[];
  is_staff: boolean;
}

export interface TrackingFeedEntry {
  id: number;
  bill: BillListItem;
  change_type: string;
  old_value: Record<string, unknown> | null;
  new_value: Record<string, unknown>;
  created_at: string;
}

export interface TrackingFeed {
  entries: TrackingFeedEntry[];
}

export type TrackingMembership = {
  bills: { bill: {id: number} }[];
  legislators: { representative: {id: number} }[];
  topics: { topic: {id: number} }[];
};
export function getMyTracking(options: PersonalizedRequestOptions & {membershipOnly: true}): Promise<TrackingMembership>;
export function getMyTracking(options?: PersonalizedRequestOptions): Promise<TrackingSummary>;
export function getMyTracking(options: PersonalizedRequestOptions & {membershipOnly?: boolean} = {}): Promise<TrackingMembership> {
  return authGet<TrackingMembership>(options.membershipOnly ? "/api/tracking/?view=membership" : "/api/tracking/", options);
}

export interface SavedBillSearch {
  id: number;
  name: string;
  query_json: Record<string, unknown>;
  last_opened_at: string | null;
  last_opened_activity_sequence: number | null;
  new_result_count: number;
}

export function getSavedBillSearches(): Promise<{
  count: number;
  results: SavedBillSearch[];
}> {
  return authGet("/api/saved-searches/");
}

export function createSavedBillSearch(
  name: string,
  query: Record<string, unknown>,
): Promise<SavedBillSearch> {
  return authPost("/api/saved-searches/", { name, query });
}

export function getSavedBillSearchResults(
  id: number,
): Promise<BillsPage & { result_watermark: string }> {
  return authGet(`/api/saved-searches/${id}/results/`);
}

export function openSavedBillSearch(
  id: number,
  resultWatermark: string,
): Promise<{
  previous_activity_sequence: number | null;
  last_opened_activity_sequence: number;
  last_opened_at: string;
}> {
  return authPost(`/api/saved-searches/${id}/open/`, {
    result_watermark: resultWatermark,
  });
}

export function getTrackingFeed(params?: { limit?: number }): Promise<TrackingFeed> {
  const sp = new URLSearchParams();
  if (params?.limit != null) sp.set("limit", String(params.limit));
  const q = sp.toString();
  return authGet<TrackingFeed>(`/api/tracking/feed/${q ? `?${q}` : ""}`);
}

type TrackingMutationOptions = PersonalizedRequestOptions & { source?: "recommendation" };

export async function sessionMutation<T>(request: (options: PersonalizedRequestOptions) => Promise<T>, options: PersonalizedRequestOptions): Promise<T> {
  const initial = options.scope ?? capturePersonalizedScope();
  assertPersonalizedScope(initial, options.signal);
  const scope = { ...initial };
  const controller = new AbortController();
  // Each accepted follow owns its request until completion. Recommendation
  // read invalidation must still allow concurrent same-account writes to finish.
  const unsubscribe = subscribePersonalizedChanges(change => {
    if (change.scope.sessionGeneration !== scope.sessionGeneration) controller.abort();
    else scope.interestGeneration = change.scope.interestGeneration;
  });
  const cancel = () => {
    const current = capturePersonalizedScope();
    if (current.sessionGeneration !== initial.sessionGeneration || current.interestGeneration === initial.interestGeneration) controller.abort();
  };
  options.signal?.addEventListener("abort", cancel, { once: true });
  try {
    const result = await request({ scope, signal: controller.signal });
    assertPersonalizedScope(scope, controller.signal);
    // The caller decides which cached reads this successful write invalidates.
    return result;
  } finally {
    unsubscribe();
    options.signal?.removeEventListener("abort", cancel);
  }
}

async function trackingMutation<T>(request: (options: PersonalizedRequestOptions) => Promise<T>, options: TrackingMutationOptions): Promise<T> {
  const scope = options.scope ?? capturePersonalizedScope();
  const result = await sessionMutation(request, { ...options, scope });
  if (scope.sessionGeneration === capturePersonalizedScope().sessionGeneration) announceTrackingChange(options.source);
  return result;
}

export function trackBill(billId: number, options: TrackingMutationOptions = {}): Promise<TrackedBillItem> {
  return trackingMutation(request => authPost<TrackedBillItem>("/api/tracking/bills/", { bill: billId }, request), options);
}

export function untrackBill(billId: number, options: TrackingMutationOptions = {}): Promise<void> {
  return trackingMutation(request => authDelete(`/api/tracking/bills/${billId}/`, request), options);
}

export function trackTopic(topicId: number, options: TrackingMutationOptions = {}): Promise<TrackedTopicItem> {
  return trackingMutation(request => authPost<TrackedTopicItem>("/api/tracking/topics/", { topic: topicId }, request), options);
}

export function untrackTopic(topicId: number, options: TrackingMutationOptions = {}): Promise<void> {
  return trackingMutation(request => authDelete(`/api/tracking/topics/${topicId}/`, request), options);
}

export function trackLegislator(
  representativeId: number,
  options: TrackingMutationOptions = {},
): Promise<TrackedLegislatorItem> {
  return trackingMutation(request => authPost<TrackedLegislatorItem>("/api/tracking/legislators/", {
    representative: representativeId,
  }, request), options);
}

export function untrackLegislator(representativeId: number, options: TrackingMutationOptions = {}): Promise<void> {
  return trackingMutation(request => authDelete(`/api/tracking/legislators/${representativeId}/`, request), options);
}

export interface IngestionTaskResponse {
  task_id: string;
  task_name: string;
  jurisdiction?: string;
  congress?: number;
  session?: number;
}

export interface IngestBillResponse {
  work_item_id: number;
  status: "pending" | "dispatched" | "processing" | "succeeded" | "dead";
  status_url: string;
  tracking_status: "pending" | "fulfilled";
  bill_id: number | null;
}

export function ingestBill(params: {
  congress: number;
  billType: string;
  billNumber: string;
}): Promise<IngestBillResponse> {
  return authPost<IngestBillResponse>("/api/ingestion/bills/", {
    congress: params.congress,
    bill_type: params.billType,
    bill_number: params.billNumber,
  });
}

export function triggerPollCongress(params: {
  jurisdiction: string;
  congress: number;
}): Promise<IngestionTaskResponse> {
  return authPost<IngestionTaskResponse>("/api/ingestion/poll-congress/", {
    jurisdiction: params.jurisdiction,
    congress: params.congress,
  });
}

export function triggerDocumentBackfill(params: {
  session: number;
}): Promise<IngestionTaskResponse> {
  return authPost<IngestionTaskResponse>("/api/ingestion/backfill-documents/", {
    session: params.session,
  });
}

export function triggerTopicBackfill(params: {
  session: number;
}): Promise<IngestionTaskResponse> {
  return authPost<IngestionTaskResponse>("/api/ingestion/backfill-topics/", {
    session: params.session,
  });
}

export interface LLMSettings {
  saved_credentials?: {provider: string; selected_model: string; key_suffix: string; revision: number}[];
  models: {provider: string; model: string; free: boolean}[];
  feature_available: boolean;
  configured: boolean;
  provider: string;
  key_suffix: string | null;
  revision: number | null;
  enabled: boolean;
  validation_status: "unverified" | "valid" | "invalid";
  validated_revision: number | null;
  validated_at: string | null;
  requested_model: string;
}

export function getLLMSettings(): Promise<LLMSettings> {
  return authGet<LLMSettings>("/api/settings/llm/");
}

export function updateLLMSettings(
  values: { api_key?: string; enabled?: boolean; provider?: string; requested_model?: string },
  scopedProvider?: string,
): Promise<LLMSettings> {
  const path = scopedProvider ? `credentials/${encodeURIComponent(scopedProvider)}/` : "";
  return authPut<LLMSettings>(`/api/settings/llm/${path}`, values);
}

export function validateLLMCredential(provider?: string): Promise<LLMSettings> {
  const path = provider ? `credentials/${encodeURIComponent(provider)}/` : "";
  return authPost<LLMSettings>(`/api/settings/llm/${path}validate/`);
}

export function deleteLLMSettings(provider?: string): Promise<void> {
  const path = provider ? `credentials/${encodeURIComponent(provider)}/` : "";
  return authDelete(`/api/settings/llm/${path}`);
}

export interface PublicCapabilities {
  llm_enhancements: boolean;
}

export function getPublicCapabilities(): Promise<PublicCapabilities> {
  return publicGet<PublicCapabilities>("/api/capabilities/");
}

export interface EnhancementConfirmation {
  rerun_after?: number;
  source_fingerprint: string;
  request_fingerprint: string;
  credential_revision: number;
}

export interface EnhancementUsage {
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
}

export interface EnhancementCitedSource {
  referenced_laws?: {heading: string; url: string}[];
  source_ref: string;
  label: "Cited source";
  quoted_text: string;
  section_label: string | null;
  start_char: number | null;
  end_char: number | null;
}

export interface EnhancementAtomicItem {
  text: string;
  source_refs: string[];
  cited_sources: EnhancementCitedSource[];
}

export interface EnhancementObligation {
  funding_text?: string;
  actor: string;
  modality: "required" | "prohibited" | "permitted" | "unspecified";
  action: string;
  conditions: string | null;
  source_refs: string[];
  cited_sources: EnhancementCitedSource[];
}

export interface EnhancementFundingTiming extends EnhancementAtomicItem {
  kind: "funding" | "timing";
}

export interface EnhancementUncertainLanguage extends EnhancementAtomicItem {
  why_it_matters: string;
}

export interface EnhancementResult {
  schema_version: "1.1" | "1.2" | "1.3";
  glossary?: (EnhancementAtomicItem & { definition_id: string; contract_id: number; term: string; definition: string; source_quotes: {source_ref: string; quote: string}[] })[];
  overview: EnhancementAtomicItem[];
  key_impacts: EnhancementAtomicItem[];
  obligations: EnhancementObligation[];
  funding_and_timing: EnhancementFundingTiming[];
  uncertain_language: EnhancementUncertainLanguage[];
}

export interface ReaderEnhancementIdentity {
  contract_id: number | null;
  contract_hash: string | null;
  document_id: number;
  document_content_hash: string;
}
export interface ReaderExplanationItem extends ReaderEnhancementIdentity {
  contract_id: number;
  contract_hash: string;
  kind: "line_item" | "financial_item" | "definition";
  item_id: string;
  target_id: string;
  original_text: string;
  status: "explained" | "unresolved";
  text: string | null;
  unresolved_reason: string | null;
  source_quotes: { source_ref: string; quote: string }[];
  cited_sources: EnhancementCitedSource[];
}
export interface ReaderEnhancementResult {
  schema_version: "1.4";
  claim_contract?: "claims-1";
  coverage_gaps?: { possible_money?: boolean; cited_sources: EnhancementCitedSource[] }[];
  identity: ReaderEnhancementIdentity;
  summary: { text: string; cited_sources: EnhancementCitedSource[] }[];
  explanations: ReaderExplanationItem[];
  source_review?: {
    reviewed_sources: string[];
    financial_items: { label: string; amount_display: string; text: string; fiscal_years: number[]; cited_sources: EnhancementCitedSource[] }[];
    additional_changes: { text: string; cited_sources: EnhancementCitedSource[] }[];
    policy_changes?: { title: string; text: string; cited_sources: EnhancementCitedSource[] }[];
  };
}

export type AnalysisCondition = { operator: "leaf"; text: string; evidence_ids: string[] }
  | { operator: "all" | "any"; children: AnalysisCondition[] };
export interface SourceFirstResult {
  schema_version: "2.0-source-first";
  document_fingerprint: string;
  pipeline_version: string;
  synopsis: { text: string; explanation_ids: string[]; status: "complete" | "partial" | "unavailable" };
  coverage: { unit_ids: string[]; unresolved_unit_ids: string[]; context_limited_unit_ids?: string[]; omitted_source_ranges: unknown[]; inventory_complete: false };
  quality: { mechanical_status: string; semantic_review_status: string };
  provisions: Array<{
    id: string; unit_id: string; status: "explained" | "unresolved";
    summary: string; details: string[]; unresolved_reason: string | null;
    source_limitations?: string[];
    claims: Array<{ funding_text?: string; actor: string | null; action: string; modality: string;
      money: Array<{ amount: string | null; currency: string | null; measure: string | null;
        comparator: string | null; purpose: string | null; period: string | null; base: string | null }>;
      conditions: AnalysisCondition | null; exceptions: AnalysisCondition[]; evidence_ids: string[] }>;
    evidence: Array<{ id: string; text: string; section_label: string; url: string; start: number; end: number; text_sha256: string }>;
  }>;
}

export interface EnhancementAttempt {
  id: number;
  sequence: number;
  status: EnhancementStatus;
  credential_revision: number;
  estimated_input_tokens: number;
  usage: EnhancementUsage;
  resolved_model: string | null;
  failure_category: string | null;
  failure_detail?: { code: string; message: string; path: string; stage?: "main_analysis" | "glossary_batch" | "reader_batch"; batch_index?: number } | null;
  retry_allowed: boolean;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
}

export type EnhancementStatus =
  | "pending"
  | "running"
  | "succeeded"
  | "failed"
  | "refused"
  | "outcome_unknown"
  | "paused";

export interface BillEnhancement {
  shared?: boolean;
  id: number;
  bill_id: number;
  status: EnhancementStatus;
  provider: string;
  requested_model: string;
  reasoning_effort: string;
  prompt_version: string;
  output_schema_version: string;
  source_packet_version: string;
  source_fingerprint: string;
  request_fingerprint: string;
  truncated: boolean;
  coverage_notice: string | null;
  disclaimer: string;
  usage: EnhancementUsage;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
  latest_attempt: EnhancementAttempt | null;
  result?: EnhancementResult | SourceFirstResult | ReaderEnhancementResult | null;
  published_attempt_id?: number | null;
  result_completeness?: "complete" | "partial" | "none";
  has_unfinished_parts?: boolean;
  unfinished_part_count?: number;
  attempts?: EnhancementAttempt[];
  poll_after_seconds?: number | null;
  stale?: boolean;
  source_compatible?: boolean;
  active_reader?: BillEnhancement | null;
}

export interface BillEnhancementEstimate {
  rerun_after?: number;
  cost_status?: "free" | "unknown";
  estimator?: string;
  claim_review_batches?: number | null;
  reader_coverage?: { total_count: number; selected_count: number; unavailable_count: number; batch_count: number; unavailable: { target_id: string; reason: string }[] } | null;
  feature_available: boolean;
  can_enhance: boolean;
  unavailable_reason: string | null;
  credential_revision: number | null;
  provider?: string;
  requested_model: string;
  reasoning_effort?: string;
  prompt_version?: string;
  output_schema_version?: string;
  source_packet_version?: string;
  source_fingerprint?: string;
  request_fingerprint?: string;
  serialized_request_bytes?: number;
  estimated_input_tokens?: number;
  max_output_tokens?: number;
  aggregate_budget?: { maximum_calls: number; maximum_input: number; maximum_output: number } | null;
  glossary_coverage?: { eligible_definitions: number; batch_count: number } | null;
  max_output_includes_reasoning?: boolean;
  truncated?: boolean;
  coverage_notice?: string | null;
  source_description?: string;
  matching_enhancement?: BillEnhancement | null;
  unfinished_part_count?: number;
}

export interface BillEnhancementsPage {
  count: number;
  next: string | null;
  previous: string | null;
  results: BillEnhancement[];
}

// Following or unfollowing does not change an estimate or a confirmed attempt.
function enhancementRequestOptions(): PersonalizedRequestOptions {
  return { scope: { ...capturePersonalizedScope(), sessionOnly: true } };
}

export function getBillEnhancementEstimate(
  billId: number, rerun = false,
): Promise<BillEnhancementEstimate> {
  return authGet<BillEnhancementEstimate>(
    `/api/bills/${billId}/enhancements/estimate/${rerun ? "?rerun=1" : ""}`,
    enhancementRequestOptions(),
  );
}

export function getBillEnhancements(
  billId: number,
  options: { page?: number; pageSize?: number } = {},
): Promise<BillEnhancementsPage> {
  const search = new URLSearchParams();
  if (options.page != null) search.set("page", String(options.page));
  if (options.pageSize != null) search.set("page_size", String(options.pageSize));
  const query = search.toString();
  return authGet<BillEnhancementsPage>(
    `/api/bills/${billId}/enhancements/${query ? `?${query}` : ""}`,
    enhancementRequestOptions(),
  );
}

export async function getPublicBillReader(billId: number): Promise<BillEnhancement | null> {
  try {
    return await publicGet<BillEnhancement>(`/api/bills/${billId}/reader/`, { credentials: "omit" });
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

export async function getLatestBillEnhancement(
  billId: number,
): Promise<BillEnhancement | null> {
  try {
    return await authGet<BillEnhancement>(
      `/api/bills/${billId}/enhancements/latest/`,
      enhancementRequestOptions(),
    );
  } catch (error) {
    if (error instanceof ApiError && error.status === 404) return null;
    throw error;
  }
}

export function getBillEnhancement(
  billId: number,
  enhancementId: number,
): Promise<BillEnhancement> {
  return authGet<BillEnhancement>(
    `/api/bills/${billId}/enhancements/${enhancementId}/`,
    enhancementRequestOptions(),
  );
}

export function createBillEnhancement(
  billId: number,
  confirmation: EnhancementConfirmation,
): Promise<BillEnhancement> {
  return authPost<BillEnhancement>(
    `/api/bills/${billId}/enhancements/`,
    confirmation,
    enhancementRequestOptions(),
  );
}

export function retryBillEnhancement(
  billId: number,
  enhancementId: number,
  confirmation: EnhancementConfirmation,
): Promise<BillEnhancement> {
  return authPost<BillEnhancement>(
    `/api/bills/${billId}/enhancements/${enhancementId}/retry/`,
    confirmation,
    enhancementRequestOptions(),
  );
}
