export interface PackWorkingCopy { recordId: string; revision: number; changes: Record<string, string> }
export function commitCopy(copy: PackWorkingCopy, path: string, text: string): PackWorkingCopy {
  return { ...copy, revision: copy.revision + 1, changes: { ...copy.changes, [path]: text } };
}
