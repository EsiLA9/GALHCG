export interface PlayerState { gold: number; spotIds: string[] }
export function serializeGameSave(state: PlayerState): string {
  return JSON.stringify(state);
}
