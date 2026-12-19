import { coreBaseUrl } from "./client";

export interface CharacterState {
  trust: number;
  attachment: number;
  familiarity: number;
  loss: number;
  significance: number;
  boundary_comfort: number;
}

export interface FetchCharacterStateOptions {
  sessionId?: string;
  baseUrl?: string;
  fetchImpl?: typeof fetch;
}

/** 读取六维 PersonModel（只读）；无记录时后端也返回默认状态。 */
export async function fetchCharacterState(
  options: FetchCharacterStateOptions = {},
): Promise<CharacterState | null> {
  const { sessionId = "lingxin", baseUrl = coreBaseUrl(), fetchImpl = fetch } = options;
  const params = new URLSearchParams({ session_id: sessionId });
  const response = await fetchImpl(
    `${baseUrl.replace(/\/+$/, "")}/character/state?${params.toString()}`,
    { headers: { Accept: "application/json" } },
  );
  if (!response.ok) {
    throw new Error(`GET /character/state 返回 ${response.status}`);
  }
  const body = (await response.json()) as { state?: CharacterState | null };
  return body.state ?? null;
}
